select cust_id as customer_id, full_nm as customer_name, birth_dt as birth_date, seg_cd as segment_code, home_branch_id as branch_id
from {{ source('raw', 'crm_customer') }}
