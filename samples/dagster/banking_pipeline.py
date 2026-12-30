"""Sample Dagster job: build the dbt project, then publish its artifacts to HDFS."""

import os
import shutil
from pathlib import Path

from dagster import AssetExecutionContext, Definitions, define_asset_job
from dagster_dbt import DbtCliResource, DbtProject, dbt_assets
from publish_dbt_artifacts import publish

project = DbtProject(project_dir=Path(os.environ["DBT_PROJECT_DIR"]), profiles_dir=os.environ["DBT_PROJECT_DIR"])
project.prepare_if_dev()


@dbt_assets(manifest=project.manifest_path, name="banking_customer")
def banking_customer(context: AssetExecutionContext, dbt: DbtCliResource):
    build = dbt.cli(["build"], context=context)
    yield from build.stream()
    target = Path(build.target_path)
    kept = target / "build_run_results.json"
    shutil.copy(target / "run_results.json", kept)  # docs generate overwrites it
    dbt.cli(["docs", "generate"], target_path=target).wait()
    run_id = publish(target, os.environ["ARTIFACT_ROOT"], "prod", "banking_customer", "trino-main", run_results=kept)
    context.log.info("published %s", run_id)


defs = Definitions(
    assets=[banking_customer],
    jobs=[define_asset_job("publish_customer_360")],
    resources={"dbt": DbtCliResource(project_dir=project)},
)
