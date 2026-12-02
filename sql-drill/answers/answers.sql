-- 정답 예시(SQLite). 다른 방법으로 풀어도 결과만 같으면 맞음.
-- 기준일: 2026-11-30

-- Q1
SELECT c.id, c.name, COALESCE(SUM(l.qty * l.unit_price), 0) AS order_amount
FROM customers c
LEFT JOIN sales_orders o ON o.customer_id = c.id
LEFT JOIN so_lines l ON l.so_id = o.id
GROUP BY c.id, c.name
ORDER BY order_amount DESC;

-- Q2
SELECT i.id, i.name
FROM items i
WHERE i.type = 'FG'
  AND NOT EXISTS (SELECT 1 FROM so_lines l WHERE l.item_id = i.id);

-- Q3
SELECT i.id, i.name, COALESCE(SUM(m.qty), 0) AS stock
FROM items i
LEFT JOIN stock_moves m ON m.item_id = i.id
GROUP BY i.id, i.name
ORDER BY i.id;

-- Q4
SELECT item_id, SUM(qty) AS stock
FROM stock_moves
GROUP BY item_id
HAVING SUM(qty) < 0;

-- Q5
-- 함정: so_lines와 shipments를 그냥 JOIN한 뒤 SUM하면, 출하가 여러 번인 라인에서 수주량이 여러 번 더해진다.
-- 출하를 먼저 라인별로 합친 다음 붙인다.
SELECT l.so_id, l.line_no, l.item_id, l.qty AS order_qty,
       COALESCE(s.shipped, 0) AS shipped_qty,
       l.qty - COALESCE(s.shipped, 0) AS remain_qty
FROM so_lines l
LEFT JOIN (SELECT so_id, line_no, SUM(qty) AS shipped FROM shipments GROUP BY so_id, line_no) s
       ON s.so_id = l.so_id AND s.line_no = l.line_no
WHERE l.qty - COALESCE(s.shipped, 0) > 0;

-- Q6
WITH remain AS (
  SELECT l.so_id, l.line_no, l.qty - COALESCE(SUM(s.qty), 0) AS remain_qty
  FROM so_lines l
  LEFT JOIN shipments s ON s.so_id = l.so_id AND s.line_no = l.line_no
  GROUP BY l.so_id, l.line_no, l.qty
)
SELECT r.so_id, r.line_no, c.name, o.due_date, r.remain_qty,
       CAST(julianday('2026-11-30') - julianday(o.due_date) AS INTEGER) AS days_late
FROM remain r
JOIN sales_orders o ON o.id = r.so_id
JOIN customers c ON c.id = o.customer_id
WHERE r.remain_qty > 0 AND o.due_date < '2026-11-30'
ORDER BY days_late DESC;

-- Q7
WITH ar AS (
  SELECT i.customer_id, SUM(i.amount - COALESCE(p.paid, 0)) AS ar_balance
  FROM invoices i
  LEFT JOIN (SELECT invoice_id, SUM(amount) AS paid FROM payments GROUP BY invoice_id) p ON p.invoice_id = i.id
  GROUP BY i.customer_id
),
backlog AS (
  SELECT o.customer_id, SUM((l.qty - COALESCE(s.shipped, 0)) * l.unit_price) AS open_order
  FROM so_lines l
  JOIN sales_orders o ON o.id = l.so_id
  LEFT JOIN (SELECT so_id, line_no, SUM(qty) AS shipped FROM shipments GROUP BY so_id, line_no) s
         ON s.so_id = l.so_id AND s.line_no = l.line_no
  GROUP BY o.customer_id
)
SELECT c.id, c.name,
       COALESCE(ar.ar_balance, 0) AS ar_balance,
       COALESCE(b.open_order, 0) AS open_order,
       COALESCE(ar.ar_balance, 0) + COALESCE(b.open_order, 0) AS credit_used,
       c.credit_limit,
       CASE WHEN COALESCE(ar.ar_balance, 0) + COALESCE(b.open_order, 0) > c.credit_limit THEN 'Y' ELSE 'N' END AS over_limit
FROM customers c
LEFT JOIN ar ON ar.customer_id = c.id
LEFT JOIN backlog b ON b.customer_id = c.id
ORDER BY credit_used DESC;

-- Q8
WITH open_inv AS (
  SELECT i.customer_id, i.due_date, i.amount - COALESCE(SUM(p.amount), 0) AS open_amt
  FROM invoices i
  LEFT JOIN payments p ON p.invoice_id = i.id
  GROUP BY i.id, i.customer_id, i.due_date, i.amount
  HAVING i.amount - COALESCE(SUM(p.amount), 0) > 0
),
aged AS (
  SELECT customer_id, open_amt, julianday('2026-11-30') - julianday(due_date) AS d FROM open_inv
)
SELECT c.name,
       SUM(CASE WHEN d <= 0 THEN open_amt ELSE 0 END) AS not_due,
       SUM(CASE WHEN d BETWEEN 1 AND 15 THEN open_amt ELSE 0 END) AS d1_15,
       SUM(CASE WHEN d BETWEEN 16 AND 30 THEN open_amt ELSE 0 END) AS d16_30,
       SUM(CASE WHEN d > 30 THEN open_amt ELSE 0 END) AS d31_plus,
       SUM(open_amt) AS total
FROM aged a
JOIN customers c ON c.id = a.customer_id
GROUP BY c.id, c.name
ORDER BY total DESC;

-- Q9
SELECT month, sales, SUM(sales) OVER (ORDER BY month) AS cumulative
FROM (SELECT substr(invoice_date, 1, 7) AS month, SUM(amount) AS sales FROM invoices GROUP BY substr(invoice_date, 1, 7))
ORDER BY month;

-- Q10
SELECT c.name, SUM(i.amount) AS sales, RANK() OVER (ORDER BY SUM(i.amount) DESC) AS rnk
FROM invoices i
JOIN customers c ON c.id = i.customer_id
GROUP BY c.id, c.name;

-- Q11
WITH priced AS (
  SELECT l.item_id, l.unit_price, o.order_date,
         ROW_NUMBER() OVER (PARTITION BY l.item_id ORDER BY o.order_date DESC) AS rn,
         LEAD(l.unit_price) OVER (PARTITION BY l.item_id ORDER BY o.order_date DESC) AS prev_price
  FROM po_lines l
  JOIN purchase_orders o ON o.id = l.po_id
)
SELECT item_id, unit_price AS last_price, prev_price, unit_price - prev_price AS change
FROM priced
WHERE rn = 1;

-- Q12
WITH RECURSIVE explode(item_id, qty) AS (
  SELECT child_id, qty FROM bom WHERE parent_id = 'F02'
  UNION ALL
  SELECT b.child_id, e.qty * b.qty
  FROM explode e
  JOIN bom b ON b.parent_id = e.item_id
)
SELECT e.item_id, SUM(e.qty) AS qty_per_unit
FROM explode e
JOIN items i ON i.id = e.item_id
WHERE i.type = 'RAW'
GROUP BY e.item_id;

-- Q13
WITH RECURSIVE backlog AS (
  SELECT l.item_id, SUM(l.qty) - COALESCE((SELECT SUM(s.qty) FROM shipments s JOIN so_lines x ON x.so_id = s.so_id AND x.line_no = s.line_no WHERE x.item_id = l.item_id), 0) AS qty
  FROM so_lines l
  GROUP BY l.item_id
),
explode(item_id, qty) AS (
  SELECT b.child_id, bl.qty * b.qty FROM backlog bl JOIN bom b ON b.parent_id = bl.item_id WHERE bl.qty > 0
  UNION ALL
  SELECT b.child_id, e.qty * b.qty FROM explode e JOIN bom b ON b.parent_id = e.item_id
),
need AS (
  SELECT e.item_id, SUM(e.qty) AS need FROM explode e JOIN items i ON i.id = e.item_id WHERE i.type = 'RAW' GROUP BY e.item_id
),
stock AS (SELECT item_id, SUM(qty) AS stock FROM stock_moves GROUP BY item_id)
SELECT n.item_id, n.need, COALESCE(s.stock, 0) AS stock,
       MAX(n.need - COALESCE(s.stock, 0), 0) AS shortage
FROM need n
LEFT JOIN stock s ON s.item_id = n.item_id
ORDER BY n.item_id;

-- Q14
WITH cur AS (SELECT item_id, SUM(qty) AS qty FROM stock_moves GROUP BY item_id)
SELECT COALESCE(l.item_code, c.item_id) AS item, l.qty AS legacy_qty, c.qty AS new_qty,
       COALESCE(c.qty, 0) - COALESCE(l.qty, 0) AS diff
FROM legacy_stock l
FULL OUTER JOIN cur c ON c.item_id = l.item_code
WHERE l.item_code IS NULL OR c.item_id IS NULL OR l.qty <> c.qty;

-- Q15
SELECT id, name, biz_no
FROM suppliers
WHERE REPLACE(biz_no, '-', '') IN (
  SELECT REPLACE(biz_no, '-', '') FROM suppliers GROUP BY REPLACE(biz_no, '-', '') HAVING COUNT(*) > 1
);

-- Q16
SELECT l.po_id, l.line_no, l.item_id, v.name AS supplier, l.qty AS order_qty,
       COALESCE(r.rcv, 0) AS received, l.qty - COALESCE(r.rcv, 0) AS remain
FROM po_lines l
JOIN purchase_orders o ON o.id = l.po_id
JOIN suppliers v ON v.id = o.supplier_id
LEFT JOIN (SELECT po_id, line_no, SUM(qty) AS rcv FROM receipts GROUP BY po_id, line_no) r
       ON r.po_id = l.po_id AND r.line_no = l.line_no
WHERE l.qty - COALESCE(r.rcv, 0) > 0;
