-- Remove VERIFY-* synthetic fixture rows (safe for lab UC3-* data).
DELETE inv FROM pr_inventory inv
  JOIN parts_inventory p ON p.id=inv.part_id
  WHERE p.part_number LIKE 'VERIFY-%';
DELETE FROM pr_reorder_log WHERE part_number LIKE 'VERIFY-%';
DELETE pp FROM product_parts pp
  JOIN parts_inventory p ON p.id=pp.part_id
  WHERE p.part_number LIKE 'VERIFY-%';
DELETE ps FROM part_suppliers ps
  JOIN parts_inventory p ON p.id=ps.part_id
  WHERE p.part_number LIKE 'VERIFY-%';
DELETE FROM supplier_change_audit WHERE part_number LIKE 'VERIFY-%';
DELETE FROM parts_inventory WHERE part_number LIKE 'VERIFY-%';
DELETE FROM products WHERE product_name LIKE 'VERIFY Product %';
DELETE FROM suppliers WHERE name LIKE 'VERIFY %';
