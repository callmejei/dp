select loan_id, cust_id as customer_id, prod_cd as product_code, princ_amt as principal_amount, os_amt as outstanding_amount,
  ccy_cd as currency_code, start_dt as start_date, sts_cd as status_code
from {{ source('raw', 'loan_facility') }}
where sts_cd <> 'TEST'
