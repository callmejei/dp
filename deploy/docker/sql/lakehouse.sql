-- Invented raw data that the sample dbt project reads through Trino.
CREATE SCHEMA raw;
CREATE TABLE raw.crm_customer (cust_id bigint, full_nm varchar(100), birth_dt date, seg_cd varchar(10), home_branch_id integer, crt_ts timestamp);
CREATE TABLE raw.loan_facility (loan_id bigint, cust_id bigint, prod_cd varchar(10), princ_amt decimal(18,2), os_amt decimal(18,2), ccy_cd varchar(3), start_dt date, sts_cd varchar(10));
INSERT INTO raw.crm_customer SELECT i, 'Test Person '||i, date '1970-01-01'+i*37, CASE i%3 WHEN 0 THEN 'PREM' ELSE 'MASS' END, 1+i%2, now() FROM generate_series(1,200) i;
INSERT INTO raw.loan_facility SELECT i, 1+i%200, CASE i%2 WHEN 0 THEN 'HOME' ELSE 'AUTO' END, 10000+i, 5000+i, 'SGD', date '2024-01-01'+i%300, CASE i%20 WHEN 0 THEN 'TEST' ELSE 'OPEN' END FROM generate_series(1,500) i;
CREATE SCHEMA analytics;
CREATE VIEW analytics.customer_segment_view AS
  SELECT cust_id AS customer_id, CASE seg_cd WHEN 'PREM' THEN 'Premium' ELSE 'Mass' END AS segment_name, home_branch_id AS branch_id FROM raw.crm_customer;
