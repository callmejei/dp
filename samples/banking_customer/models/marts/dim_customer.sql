select customer_id, customer_name, birth_date, segment_code, branch_id from {{ ref('stg_customer') }}
