"""Import SQL dump into database and commit to ghcr.io."""

import argparse
import logging
import os
import subprocess
from time import sleep

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

DOCKER_COMPOSE = ["docker", "compose", "-f", "docker-compose.build.yml"]


def run(cmd: list[str], env: dict[str, str] = {}) -> subprocess.CompletedProcess:
    logger.info(f"Running command: {' '.join(cmd)}")

    try:
        return subprocess.run(
            cmd,
            check=True,
            env=env,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as e:
        logger.error(f"Command failed with error: {e.stderr}")
        raise


def start_db(env: dict[str, str]):
    """Start database service and wait for it to be ready."""
    run([*DOCKER_COMPOSE, "down", "-v"], env=env)
    run([*DOCKER_COMPOSE, "up", "-d", "db"], env=env)

    cmd = [*DOCKER_COMPOSE, "exec", "-T", "db", "pg_isready", "-U", "dhis", "-d", "dhis"]
    for _ in range(360):
        try:
            run(cmd, env=env)
            return
        except subprocess.CalledProcessError:
            sleep(3)

    raise RuntimeError("Database did not become ready in time")


def wait_for_import(env: dict[str, str]) -> str:
    """Wait for data import to be complete."""
    r = run([*DOCKER_COMPOSE, "ps", "-q", "db"], env=env)
    container_id = r.stdout.strip()
    if not container_id:
        raise RuntimeError("DB container not found")

    for _ in range(360):
        p = run(["docker", "logs", container_id, "--tail=100"], env=env)
        if "database system is ready to accept connections" in p.stderr:
            return container_id
        sleep(3)

    raise RuntimeError("Database import did not complete in time")


def commit_db_image(container_id: str, registry: str, image_name: str, image_tag: str) -> str:
    """Commit database container to a new image."""
    image = f"{registry}/{image_name}:{image_tag}"
    run(["docker", "stop", container_id])
    run(["docker", "commit", container_id, image])
    return image


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Import SQL dump into DHIS2 db & commit image")
    parser.add_argument("--registry", help="Container registry")
    parser.add_argument("--image", help="Image name")
    parser.add_argument("--tag", help="Image tag")
    parser.add_argument("--db-dump-dir", help="Database dump directory")
    parser.add_argument("--db-user", help="Database user")
    parser.add_argument("--db-name", help="Database name")
    parser.add_argument("--db-password", help="Database password")
    parser.add_argument(
        "--push", action="store_true", default=False, help="Push the image to the registry"
    )
    args = parser.parse_args()

    if args.db_dump_dir.startswith("./") or args.db_dump_dir.startswith("/"):
        db_dump_dir = args.db_dump_dir
    else:
        db_dump_dir = f"./{args.db_dump_dir}"

    env_from_args = {
        "REGISTRY": args.registry,
        "IMAGE_NAME": args.image,
        "IMAGE_TAG": args.tag,
        "DB_DUMP_DIR": db_dump_dir,
        "POSTGRES_USER": args.db_user,
        "POSTGRES_DB": args.db_name,
        "POSTGRES_PASSWORD": args.db_password,
    }
    env = {**os.environ, **env_from_args}

    start_db(env)
    container_id = wait_for_import(env)
    image = commit_db_image(
        container_id, image_name=args.image, image_tag=args.tag, registry=env["REGISTRY"]
    )
    if args.push:
        run(["docker", "push", image])
