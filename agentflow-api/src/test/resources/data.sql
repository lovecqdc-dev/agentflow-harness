-- Default admin user mirrors deploy/postgres/init.sql without storing a plaintext password.
MERGE INTO user_account
(tenant_id, user_id, username, password_hash, roles, status)
KEY (tenant_id, username)
VALUES
('default', 'u001', 'admin', '$2a$10$YjVMvr8FKCSXBonMDcekoOJm28/AveNFHTfleYzWS/lBSkJkBmefC', '["SYSTEM_ADMIN"]', 'ACTIVE');
