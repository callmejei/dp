# Office setup

Only settings change between Docker and the office. Put passwords and tokens in the CML settings of each application, never
in a file.

## 1. What you need first

| Item | From |
|---|---|
| Python 3.12 runtime that also has the `hdfs` command | CML team |
| Three CML applications, and a service account that owns an API key with the **Application** audience | CML team |
| PostgreSQL database with a `dps` schema, an owner account and a separate application account | Database team |
| Read-only accounts for Starburst and each PostgreSQL source | Data platform team |
| A lookup account for AD, its address, and the user and group search bases | AD team |
| Kerberos principal and keytab, with read access to the artifact folder in HDFS | Hadoop team |
| LLM address, token and model names | LLM team |
| The CA file, if the office uses a private certificate authority | Security team |

## 2. Install

Unzip the package in the CML project. In a CML session with Python 3.12, from the `data-product-studio` folder:

```sh
python -m venv backend/.venv
backend/.venv/bin/pip install --require-hashes -r backend/requirements.lock
python -m venv hub-ui/.venv
hub-ui/.venv/bin/pip install --require-hashes -r hub-ui/gateway/requirements.lock
backend/.venv/bin/python scripts/generate_keys.py
```

The last command prints one secret key for `hub-ui` and one public key for `dps-api`. The UI is already built, so npm is not
needed. If a package is quarantined, ask for that exact version; do not remove `--require-hashes`.

## 3. Create the tables

In the same session, with the **owner** account:

```sh
export DPS_MIGRATION_DATABASE_URL='postgresql+psycopg://OWNER:PASSWORD@HOST:5432/DATABASE?sslmode=verify-full&sslrootcert=/path/ca.pem'
export DPS_DATABASE_APP_ROLE='APPLICATION_ACCOUNT'
backend/.venv/bin/python scripts/migrate.py
```

Characters such as `@`, `:` and `/` in a password must be written in URL form (`%40`, `%3A`, `%2F`).

## 4. Settings

### `dps-api` and `dps-worker` (the same values on both)

| Variable | Value |
|---|---|
| `DPS_DATABASE_URL` | As above, but with the **application** account |
| `DPS_CA_BUNDLE` | Path of the CA file |
| `DPS_LDAP_URL` | `ldaps://…` |
| `DPS_LDAP_BIND_DN`, `DPS_LDAP_BIND_PASSWORD` | Lookup account |
| `DPS_LDAP_USER_BASE`, `DPS_LDAP_GROUP_BASE` | Where to search. The default filters are for Active Directory and include nested groups |
| `DPS_BOOTSTRAP_ADMIN_GROUP` | AD group of the first administrators |
| `DPS_ALLOWED_HOSTS` | Hosts of Starburst and the PostgreSQL sources, separated by commas |
| `DPS_LLM_MODEL` | Model name |
| `DPS_LLM_SEND_SQL` | `true` or `false`. Literal values are always removed from SQL |
| `DPS_ARTIFACT_ROOT`, `DPS_ARTIFACT_ENVIRONMENTS` | HDFS folder, for example `/data/dps/artifacts`, and `prod` |
| `DPS_PORTAL_MODE` | `manual` until the portal's API is known, then `rest` |
| `DPS_PORTAL_HELP` | In manual mode: what users should do, with the portal's address |

### `dps-api` only

| Variable | Value |
|---|---|
| `DPS_HUB_PUBLIC_KEY` | Public key from step 2 |
| `DPS_HUB_SERVICE_USER` | The CML user name that owns the API key |

### `dps-worker` only

| Variable | Value |
|---|---|
| `DPS_KERBEROS_PRINCIPAL`, `DPS_KERBEROS_KEYTAB` | For automatic `kinit`. Without these, the worker needs a ticket from CML |
| `DPS_LLM_BASE_URL`, `DPS_LLM_API_KEY` | The address up to and including `/v1`, without `/chat/completions`, and the token without `Bearer`. Proxy settings are ignored |
| `DPS_LLM_API` | `openai` (default) for Qwen, DeepSeek and other OpenAI-style servers. `openai_cloud` is for OpenAI's own service and sends data outside the bank, so use it only if the bank allows it |
| `DPS_WORKER_CONCURRENCY` | Default 3, which is also the minimum: one slot never runs AI and one never takes tables wider than 40 columns |
| `DPS_LLM_FALLBACK_MODEL` | Optional second model |
| `DPS_LLM_JSON_MODE` | `json_object` (default), `json_schema` or `prompt`. Use `prompt` if the server refuses the others |
| `DPS_LLM_TIMEOUT_SECONDS`, `DPS_LLM_MAX_TOKENS` | Default 180 and 8000. Raise both if a reasoning model is cut off |
| `DPS_SOURCE_…` | One password for each data source. You choose the name after `DPS_SOURCE_` |
| `DPS_PORTAL_BASE_URL`, `DPS_PORTAL_TOKEN` | Only when the mode is `rest` |

### `hub-ui`

| Variable | Value |
|---|---|
| `HUB_BACKEND_DPS_URL` | The `https://` address of `dps-api` |
| `HUB_CML_API_KEY` | The API key |
| `HUB_IDENTITY_PRIVATE_KEY` | Secret key from step 2. Set it here only |
| `HUB_PUBLIC_ORIGIN` | The `https://` address of `hub-ui` |
| `HUB_CA_BUNDLE` | Path of the CA file |
| `HUB_PRODUCT_NAME`, `HUB_LOGO_PATH` | Optional |

## 5. Preflight

Set the worker's variables in a CML session and run this with your own user name:

```sh
backend/.venv/bin/python scripts/preflight.py YOUR_USER_NAME
```

It checks every connection and shows no secrets. Fix each `FAIL` before you continue. Then compare the LLM models:

```sh
backend/.venv/bin/python scripts/evaluate_llm.py MODEL_1 MODEL_2
```

## 6. Start the applications

Create them in this order, with authentication **on** for all three:

| Application | Script |
|---|---|
| `dps-api` | `deploy/cml/api.py` |
| `dps-worker` | `deploy/cml/worker.py` |
| `hub-ui` | `hub-ui/deploy/cml/app.py` |

Users open only `hub-ui`. The service account needs access to `dps-api`. As an administrator, open **Administration → Settings →
Connection check** first.

| Result | Meaning |
|---|---|
| Connected, with your user name | Sign-in works |
| "CML did not accept the hub's call" | The API key was refused. Check its audience and the account's access to `dps-api` |
| "Open this service through the hub" | `REMOTE-USER` was missing or was not `DPS_HUB_SERVICE_USER`. The `dps-api` log shows which |
| "CML did not provide a signed-in user" | Check that authentication is on for `hub-ui` |
| "The service is not available right now" | `dps-api` is stopped, the address is wrong, or its certificate is not trusted |
| An application does not start | Read its log. If CML cannot reach the port, set `DPS_BIND_HOST=0.0.0.0` or `HUB_BIND_HOST=0.0.0.0` |

## 7. First use

As a member of `DPS_BOOTSTRAP_ADMIN_GROUP`, open **Administration → Settings**:

1. **Roles:** connect AD groups to Admin, Data engineer, Steward and Owner. Everyone else can use the marketplace.
2. **Approval steps:** by default one steward approves every product. If Confidential or Restricted products need a second
   approval, add a step and name its AD group. The members of that group also need the Steward role.
3. **Data sources:** add Starburst (key `trino-main`) and the PostgreSQL sources. If a Starburst catalog reads one of those
   PostgreSQL databases, link it **before** the first scan.
4. **Scan now**, then check **Jobs and health**.

## 8. Connect Dagster

Copy `integrations/publish_dbt_artifacts.py` into the Dagster project. After `dbt build` and `dbt docs generate`, call
`publish()`; `samples/dagster/banking_pipeline.py` shows how. Use the key of the Starburst source (`trino-main`) as
`source_key`. The Dagster account needs write access to the artifact folder; the worker only needs to read it.

Each run then appears under **Data product catalog → Found in dbt projects**, where a data engineer
registers it. That makes a draft product with everything the project defines.

By default one dbt project is one data product, without its staging and intermediate models. To name the product, choose its
models or make several products, add an exposure for each one:

```yaml
exposures:
  - name: customer_lending
    label: Customer lending            # product name
    type: application
    description: Customers with their loans.
    owner: { name: Lending data team, email: team@example.test }
    depends_on: [ref('dim_customer'), ref('fct_loan')]
    config:
      tags: [lending]
      meta:
        dps:
          data_product: true
          domain: lending
          subdomain: Retail loans
          also_in: ["customer / Customer profile"]   # other domains, for a cross-domain product
```

Under `dps` you can also set `purpose`, `business_owner`, `technical_owner`, `steward`, `classification`, `allowed_use`,
`access_method`, `refresh` and `freshness`. Whatever is left out is completed in the product, with AI suggestions.

Later runs update table and column texts, unless a person changed them or the product is being approved. They add new models
to a draft, and tell the owners when the product is already published. Product-level values are read only at registration.

## 9. Update or go back

1. Back up the `dps` schema.
2. Stop `dps-worker`, then `dps-api`.
3. Unzip the new version, run steps 2 (without the keys) and 3, then start the applications.

From 0.2: dbt runs that were already read cannot be registered. Products appear after the next dbt run.

To go back, restore the backup and the old folder together. An application refuses to start on the wrong table version.

## Known limits

- The LLM and portal formats are samples. If the office ones differ, only `backend/dps/adapters/llm.py` or `portal.py` changes.
- Metrics are defined and approved here, but not calculated.
- The Studio does not grant data access or check data quality.
