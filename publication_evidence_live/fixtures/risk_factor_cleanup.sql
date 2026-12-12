-- Remove RISK-* factor fixtures (isolated verify DB only).
DELETE FROM pr_reorder_log WHERE part_number LIKE 'RISK-%';
DELETE FROM pr_inventory WHERE part_number LIKE 'RISK-%';
DELETE pp FROM product_parts pp
  JOIN parts_inventory p ON p.id=pp.part_id
  WHERE p.part_number LIKE 'RISK-%';
DELETE FROM supplier_change_audit WHERE part_number LIKE 'RISK-%';
DELETE ps FROM part_suppliers ps
  JOIN parts_inventory p ON p.id=ps.part_id
  WHERE p.part_number LIKE 'RISK-%';
DELETE FROM parts_inventory WHERE part_number LIKE 'RISK-%';
DELETE FROM products WHERE product_name LIKE 'RISK Product%';
DELETE FROM suppliers WHERE name LIKE 'RISK %';
