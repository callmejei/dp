select l.loan_id, l.customer_id, l.product_code, l.principal_amount, l.outstanding_amount, l.currency_code, l.start_date, l.status_code
from {{ ref('stg_loan') }} l
join {{ ref('dim_customer') }} c on c.customer_id = l.customer_id
