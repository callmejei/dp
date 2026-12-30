# Data Product Studio

Finds tables through dbt, Trino and PostgreSQL, describes them with AI help, and turns them into approved data products
that people can find and request access to.

| Application | What it does |
|---|---|
| `hub-ui` | The shared UI, and the only address users open. Other teams add their own functions to it |
| `dps-api` | The data product backend. Accepts calls only from `hub-ui` |
| `dps-worker` | Background jobs: reads HDFS, scans sources, calls the LLM, talks to the access portal |

They share a PostgreSQL database and nothing else.

**To install it in the office, follow [docs/office-setup.md](docs/office-setup.md).**

## Run locally

Needs Docker with an NVIDIA GPU (or remove `gpus: all` in `docker-compose.yml`), and Python with the `cryptography`
package for the first command.

```sh
python scripts/generate_keys.py --local          # once; writes .env with test keys
docker compose up -d --build
docker compose exec ollama ollama pull qwen2.5:7b                                           # once, about 5 GB
docker compose exec dagster dagster job execute -m banking_pipeline -j publish_customer_360 # builds the dbt sample
```

To use OpenAI instead of the local model, add `OPENAI_API_KEY=...` to `.env` and start with
`docker compose -f docker-compose.yml -f docker-compose.openai.yml up -d`. Do this with the sample data only: table names,
column names, comments and SQL go to OpenAI. To go back, run `docker compose up -d`.

Open <http://hub-ui.localhost:8090> and choose a test user. To change user, open
<http://hub-ui.localhost:8090/_cml/logout>.

| Test user | Role | Can |
|---|---|---|
| `platform.admin` | Admin | Everything, including sources, roles and approval steps |
| `data.engineer` | Data engineer | Create, edit and submit data products |
| `business.steward` | Steward | Review and approve products, business meanings and metrics |
| `product.owner` | Owner | Publish and withdraw approved products |
| `consumer` | None | Browse the marketplace and request access |

Nobody can approve a product they prepared, not even an admin.

**Try the full flow**

1. As `data.engineer`, open **Data product catalog**, choose **Check for new dbt projects** and **Register** the dbt project.
   Or open **Create data product** and choose tables.
2. Open the draft and choose **Fill missing values with AI**. Use, edit or dismiss each suggestion, name the owners, and
   send it for approval.
3. Approve as `business.steward`.
4. Publish as `product.owner`. Find it in the marketplace as `consumer` and request access.

To play the access portal's part, grant a request with:

```sh
docker compose exec dps-api python -c "import urllib.request as u; u.urlopen(u.Request('http://mock-portal:8000/_test/REQ-00001/GRANTED', method='POST'))"
```

To start again with empty data: `docker compose down`, then `docker volume rm data-product-studio_registry`.

Locally, containers imitate the office systems. They cannot prove Kerberos, Starburst's own behaviour, real AD groups or
CML's sign-in.

## Check the code

```sh
sh scripts/test.sh      # Python lint and tests, in Docker
sh scripts/package.sh   # builds release/data-product-studio-<version>.zip
```

After changing a `requirements.in` file, run `scripts/lock.sh` as described in that file. After changing `models.py`, add a
migration in `backend/migrations/versions` and update `SCHEMA_REVISION` in `backend/dps/core/db.py`.

## Add another team's function

Add a folder in `hub-ui/src/modules`, list it in `modules/index.js` (which describes the format), and switch it on with
`HUB_MODULES`. Modules share
only `src/shell` and must not import each other. Set the backend address with `HUB_BACKEND_KNOWLEDGE_URL`; its token
audience is `knowledge`.

## Rules

- Never commit office addresses, tokens, group names, real schemas or real dbt artifacts.
- Test keys start with `test:` and are refused unless the environment is `local`.
