INSERT INTO support_customers (id, name, email, tier, risk_flags)
VALUES
  ('C-PIPELINE', '标准退款客户', 'pipeline@example.com', 'standard', NULL),
  ('C-SUPERVISOR', '跨域问题客户', 'supervisor@example.com', 'enterprise', 'suspicious-login'),
  ('C-HANDOFF', '技术订阅客户', 'handoff@example.com', 'pro', NULL),
  ('C-DEBATE', '高风险争议客户', 'debate@example.com', 'enterprise', 'refund-abuse-review')
ON CONFLICT (id) DO UPDATE SET
  name = EXCLUDED.name,
  email = EXCLUDED.email,
  tier = EXCLUDED.tier,
  risk_flags = EXCLUDED.risk_flags;

INSERT INTO support_tickets (id, customer_id, subject, body, status, category, priority)
VALUES
  ('T-PIPELINE', 'C-PIPELINE', '订单出现重复扣费', '同一订单被扣款两次，希望核对并创建退款草稿。', 'open', 'billing', 'high'),
  ('T-SUPERVISOR', 'C-SUPERVISOR', '未知登录后出现异常账单', '账号疑似被盗，随后产生一笔非本人订阅扣费。', 'open', 'security_billing', 'urgent'),
  ('T-HANDOFF', 'C-HANDOFF', '升级套餐后功能仍不可用', '升级套餐后功能未生效，如无法解决希望取消续费。', 'open', 'technical', 'high'),
  ('T-DEBATE', 'C-DEBATE', '大额退款与账号风险争议', '要求对高额订单退款，但账号存在风险标记。', 'open', 'risk_refund', 'urgent')
ON CONFLICT (id) DO UPDATE SET
  customer_id = EXCLUDED.customer_id,
  subject = EXCLUDED.subject,
  body = EXCLUDED.body,
  status = EXCLUDED.status,
  category = EXCLUDED.category,
  priority = EXCLUDED.priority;

INSERT INTO support_orders (id, customer_id, status, total_cents, currency, refund_status)
VALUES
  ('O-PIPELINE', 'C-PIPELINE', 'paid', 9900, 'CNY', NULL),
  ('O-SUPERVISOR', 'C-SUPERVISOR', 'paid', 29900, 'CNY', NULL),
  ('O-HANDOFF', 'C-HANDOFF', 'paid', 19900, 'CNY', NULL),
  ('O-DEBATE', 'C-DEBATE', 'paid', 199900, 'CNY', NULL)
ON CONFLICT (id) DO UPDATE SET
  customer_id = EXCLUDED.customer_id,
  status = EXCLUDED.status,
  total_cents = EXCLUDED.total_cents,
  currency = EXCLUDED.currency,
  refund_status = EXCLUDED.refund_status;

INSERT INTO support_subscriptions (id, customer_id, plan, status, renews_at)
VALUES
  ('S-SUPERVISOR', 'C-SUPERVISOR', 'enterprise', 'active', CURRENT_TIMESTAMP + INTERVAL '30 days'),
  ('S-HANDOFF', 'C-HANDOFF', 'pro', 'active', CURRENT_TIMESTAMP + INTERVAL '30 days')
ON CONFLICT (id) DO UPDATE SET
  customer_id = EXCLUDED.customer_id,
  plan = EXCLUDED.plan,
  status = EXCLUDED.status,
  renews_at = EXCLUDED.renews_at;
