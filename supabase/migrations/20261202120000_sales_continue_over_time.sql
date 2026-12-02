-- Align deterministic demand with the exercise's Sunday-to-Saturday pattern and
-- process elapsed simulated days exactly once.

ALTER TABLE inventory.products
  ADD COLUMN base_daily_units integer;

UPDATE inventory.products SET base_daily_units = CASE sku
  WHEN 'PAPER-A4' THEN 20
  WHEN 'PENS-BLUE' THEN 20
  WHEN 'NOTEBOOK-A5' THEN 10
  WHEN 'MARKER-BLK' THEN 8
  WHEN 'TONER-BLK' THEN 2
  WHEN 'CHAIR-ERG' THEN 1
  WHEN 'FOLDER-MAN' THEN 5
  WHEN 'BINDER-1IN' THEN 3
  WHEN 'STAPLER-M' THEN 1
  WHEN 'ENVELOPE-L' THEN 4
  WHEN 'STICKY-Y' THEN 8
  WHEN 'CLIP-PAPER' THEN 6
END;

ALTER TABLE inventory.products
  ALTER COLUMN base_daily_units SET NOT NULL,
  ADD CONSTRAINT products_base_daily_units_nonnegative CHECK (base_daily_units >= 0);

ALTER TABLE inventory.sales_history
  ADD COLUMN source text NOT NULL DEFAULT 'seed'
    CHECK (source IN ('seed','simulated')),
  ADD COLUMN unmet_units integer NOT NULL DEFAULT 0
    CHECK (unmet_units >= 0),
  ADD CONSTRAINT sales_history_sku_sale_date_unique UNIQUE (sku, sale_date);

-- Safety stock is a target, not a lower bound on physical stock during sales.
ALTER TABLE inventory.stock DROP CONSTRAINT stock_check;
ALTER TABLE inventory.demo_state DROP CONSTRAINT demo_state_check;

-- The original fixture's (sale_date, sku) primary key is equivalent to the new
-- explicit unique key; update only ordinary seed rows and leave annotated events intact.
DELETE FROM inventory.sales_history
 WHERE source='seed' AND sale_date >= DATE '2026-03-01';

UPDATE inventory.sales_history h
   SET units_sold = round(p.base_daily_units * CASE extract(dow FROM h.sale_date)::integer
     WHEN 0 THEN 1.0 WHEN 1 THEN 1.1 WHEN 2 THEN 1.0 WHEN 3 THEN 1.0
     WHEN 4 THEN 1.1 WHEN 5 THEN 1.2 WHEN 6 THEN 0.6 END)::integer
  FROM inventory.products p
 WHERE p.sku=h.sku AND h.source='seed' AND h.event_annotation IS NULL;

-- A transactional internal helper returns only orders newly transitioned to received.
CREATE OR REPLACE FUNCTION inventory._receive_due_orders_once(p_scenario text, p_date date)
RETURNS integer LANGUAGE plpgsql SECURITY INVOKER
SET search_path = pg_catalog, inventory
AS $$
DECLARE n integer;
BEGIN
  WITH received AS (
    UPDATE inventory.purchase_orders
       SET status='received', received_at=p_date
     WHERE scenario=p_scenario AND status='sent' AND due_date <= p_date
     RETURNING po_id
  ), quantities AS (
    SELECT l.sku, sum(l.quantity)::integer AS qty
      FROM received r JOIN inventory.po_lines l USING (po_id)
     GROUP BY l.sku
  ), stock_update AS (
    UPDATE inventory.stock s SET on_hand=s.on_hand+q.qty
      FROM quantities q WHERE s.sku=q.sku
    RETURNING s.sku
  )
  SELECT count(*)::integer INTO n FROM received;
  RETURN COALESCE(n,0);
END; $$;

CREATE OR REPLACE FUNCTION inventory.receive_due_orders(p_scenario text)
RETURNS integer LANGUAGE plpgsql SECURITY INVOKER
SET search_path = pg_catalog, inventory
AS $$
DECLARE d date; n integer;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtext('inventory-sales-simulation'));
  SELECT simulated_date INTO d
    FROM inventory.demo_state WHERE scenario=p_scenario FOR UPDATE;
  IF d IS NULL THEN RAISE EXCEPTION 'unknown scenario'; END IF;
  n := inventory._receive_due_orders_once(p_scenario,d);
  RETURN n;
END; $$;

CREATE OR REPLACE FUNCTION inventory.advance_clock(p_scenario text, p_days integer)
RETURNS date LANGUAGE plpgsql SECURITY INVOKER
SET search_path = pg_catalog, inventory
AS $$
DECLARE old_date date; new_date date; d date; item record;
        demand_units integer; sold_units integer; unmet integer;
BEGIN
  IF p_days IS NULL OR p_days < 0 THEN
    RAISE EXCEPTION 'days must be a nonnegative integer';
  END IF;

  -- Scenarios share inventory and one sales-history key per SKU/date.
  PERFORM pg_advisory_xact_lock(hashtext('inventory-sales-simulation'));
  SELECT simulated_date, simulated_date+p_days
    INTO old_date,new_date
    FROM inventory.demo_state
   WHERE scenario=p_scenario
   FOR UPDATE;
  IF old_date IS NULL THEN
    RAISE EXCEPTION 'unknown scenario';
  END IF;

  FOR d IN SELECT generate_series(old_date,new_date-1,interval '1 day')::date LOOP
    PERFORM inventory._receive_due_orders_once(p_scenario,d);

    FOR item IN
      SELECT p.sku,p.base_daily_units,s.on_hand
        FROM inventory.products p
        JOIN inventory.stock s USING (sku)
       WHERE p.active_scenarios @> ARRAY[p_scenario]
       ORDER BY p.sku
    LOOP
      -- A SKU/date is shared across scenarios; skip an already committed daily sale.
      IF EXISTS (SELECT 1 FROM inventory.sales_history
                  WHERE sku=item.sku AND sale_date=d AND source='simulated') THEN
        CONTINUE;
      END IF;

      demand_units := round(item.base_daily_units * CASE extract(dow FROM d)::integer
        WHEN 0 THEN 1.0 WHEN 1 THEN 1.1 WHEN 2 THEN 1.0 WHEN 3 THEN 1.0
        WHEN 4 THEN 1.1 WHEN 5 THEN 1.2 WHEN 6 THEN 0.6 END)::integer;
      sold_units := least(demand_units,item.on_hand);
      unmet := demand_units-sold_units;

      UPDATE inventory.stock SET on_hand=on_hand-sold_units WHERE sku=item.sku;
      INSERT INTO inventory.sales_history(sale_date,sku,units_sold,event_annotation,source,unmet_units)
      VALUES (d,item.sku,sold_units,NULL,'simulated',unmet)
      ON CONFLICT (sku,sale_date) DO NOTHING;
    END LOOP;
  END LOOP;

  UPDATE inventory.demo_state SET simulated_date=new_date WHERE scenario=p_scenario;
  RETURN new_date;
END; $$;

CREATE OR REPLACE FUNCTION inventory.reset_demo()
RETURNS uuid LANGUAGE plpgsql SECURITY INVOKER
SET search_path = pg_catalog, inventory
AS $$
DECLARE new_run uuid := gen_random_uuid();
BEGIN
  PERFORM pg_advisory_xact_lock(hashtext('inventory-sales-simulation'));
  PERFORM pg_advisory_xact_lock(hashtext('inventory-stage1-reset'));
  DELETE FROM inventory.sales_history WHERE source='simulated';
  DELETE FROM inventory.purchase_orders;
  DELETE FROM inventory.agent_decisions;
  UPDATE inventory.demo_state SET run_id=new_run, simulated_date=DATE '2026-03-01', budget=20000;
  UPDATE inventory.stock s SET on_hand=v.on_hand, safety_stock=v.safety_stock
    FROM (VALUES
      ('PAPER-A4',160,40),('PENS-BLUE',90,30),('NOTEBOOK-A5',65,20),('MARKER-BLK',55,20),
      ('TONER-BLK',18,5),('CHAIR-ERG',8,2),('FOLDER-MAN',75,15),('BINDER-1IN',48,10),
      ('STAPLER-M',22,5),('ENVELOPE-L',70,10),('STICKY-Y',120,20),('CLIP-PAPER',140,20)
    ) AS v(sku,on_hand,safety_stock)
   WHERE s.sku=v.sku;
  RETURN new_run;
END; $$;

REVOKE ALL ON FUNCTION inventory._receive_due_orders_once(text,date) FROM PUBLIC, anon, authenticated, service_role;

CREATE OR REPLACE FUNCTION public.inventory_get_context(p_scenario text)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY INVOKER
SET search_path = pg_catalog, inventory
AS $$
DECLARE out_json jsonb;
BEGIN
  SELECT jsonb_build_object(
    'state', (SELECT to_jsonb(d) FROM inventory.demo_state d WHERE d.scenario=p_scenario),
    'products', (SELECT COALESCE(jsonb_agg(to_jsonb(p) ORDER BY p.sku),'[]') FROM inventory.products p WHERE p.active_scenarios @> ARRAY[p_scenario]),
    'stock', (SELECT COALESCE(jsonb_agg(jsonb_build_object('sku',s.sku,'on_hand',s.on_hand,'safety_stock',s.safety_stock,
      'on_order',inventory.current_on_order(p_scenario,s.sku)) ORDER BY s.sku),'[]') FROM inventory.stock s JOIN inventory.products p USING(sku) WHERE p.active_scenarios @> ARRAY[p_scenario]),
    'sales_history', (SELECT COALESCE(jsonb_agg(jsonb_build_object('date',h.sale_date,'sku',h.sku,
      'units_sold',h.units_sold,'unmet_units',h.unmet_units,'source',h.source,'annotation',h.event_annotation)
      ORDER BY h.sale_date,h.sku),'[]')
      FROM inventory.sales_history h JOIN inventory.products p USING(sku) WHERE p.active_scenarios @> ARRAY[p_scenario]),
    'suppliers', (SELECT COALESCE(jsonb_agg(jsonb_build_object('supplier',to_jsonb(sp),'items',sp_items.items) ORDER BY sp.supplier_id),'[]')
      FROM inventory.suppliers sp JOIN LATERAL (SELECT jsonb_agg(jsonb_build_object('sku',x.sku,'unit_price',x.unit_price,'pack_size',x.pack_size,'moq',x.moq,'lead_days',x.lead_days,'price_breaks',COALESCE(pb.breaks,'[]'::jsonb)) ORDER BY x.sku) items
        FROM inventory.supplier_products x JOIN inventory.products p USING(sku)
        LEFT JOIN LATERAL (SELECT jsonb_agg(to_jsonb(b) ORDER BY b.min_units) breaks FROM inventory.price_breaks b WHERE b.supplier_id=x.supplier_id AND b.sku=x.sku) pb ON true
        WHERE x.supplier_id=sp.supplier_id AND p.active_scenarios @> ARRAY[p_scenario]) sp_items ON true),
    'messages', (SELECT COALESCE(jsonb_agg(to_jsonb(m) ORDER BY m.message_id),'[]') FROM inventory.supplier_messages m WHERE m.scenario=p_scenario),
    'open_orders', (SELECT COALESCE(jsonb_agg(to_jsonb(o)||jsonb_build_object('lines',COALESCE((SELECT jsonb_agg(to_jsonb(l) ORDER BY l.sku) FROM inventory.po_lines l WHERE l.po_id=o.po_id),'[]')) ORDER BY o.created_at),'[]') FROM inventory.purchase_orders o WHERE o.scenario=p_scenario)
  ) INTO out_json;
  IF out_json->'state' = 'null'::jsonb THEN RAISE EXCEPTION 'unknown scenario'; END IF;
  RETURN out_json;
END; $$;
