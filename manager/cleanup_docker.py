"""Inspect and remove confirmed station resources on the local Docker engine.

Depends on saved Compose definitions and Docker's resource labels. Cleanup never
uses global prune commands or passes force to image removal.
"""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit

from manager.installation import OWNERSHIP_LABEL, installation_id


COMPOSE_PREFIX = "com.docker.compose."
IMAGE_PATTERN = re.compile(r"cabek-managed-[a-z-]+:[0-9a-f]{12}-[0-9a-f]{12}")


@dataclass(frozen=True)
class DockerInventory:
    containers: tuple[tuple[str, str], ...] = ()
    networks: tuple[tuple[str, str], ...] = ()
    volumes: tuple[tuple[str, str], ...] = ()
    images: tuple[str, ...] = ()
    retained_images: tuple[str, ...] = ()

    def resource_proof(self):
        return [list(resource) for resource in (*self.networks, *self.volumes)]


def docker_command(arguments, env, timeout=30):
    result = subprocess.run(["docker", *arguments], env=env, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        action = " ".join(arguments[-2:-1] or arguments)
        raise RuntimeError(f"Docker {action} failed: {result.stderr.strip() or 'check the local Docker engine'}")
    return result.stdout.strip()


class LocalDocker:
    def __init__(self):
        environment = os.environ.copy()
        endpoint = environment.get("DOCKER_HOST")
        if environment.get("DOCKER_CONTEXT") or not endpoint:
            context = docker_command(["context", "show"], environment)
            endpoint = docker_command(
                ["context", "inspect", "--format", "{{.Endpoints.docker.Host}}", context], environment,
            )
        url = urlsplit(endpoint)
        if url.scheme != "unix" or url.netloc or not Path(url.path).is_absolute():
            raise ValueError("Select the station's local Unix-socket Docker context before cleanup.")
        self.endpoint = endpoint
        self.environment = {key: value for key, value in environment.items() if key not in ("DOCKER_HOST", "DOCKER_CONTEXT")}
        self.engine = self.command("info", "--format", "{{.ID}}")
        if not self.engine or self.engine == "<no value>":
            raise ValueError("Docker did not identify the local engine.")

    def command(self, *arguments, timeout=30):
        return docker_command(["--host", self.endpoint, *arguments], self.environment, timeout)

    def inspect(self, kind, identifiers):
        if not identifiers:
            return []
        return json.loads(self.command(kind, "inspect", *identifiers))

    def containers(self, *query):
        identifiers = self.command("container", "ls", "--all", "--quiet", "--no-trunc", *query)
        return self.inspect("container", identifiers.split())

    def project_resources(self, kind, project):
        identifiers = self.command(kind, "ls", "--quiet", "--filter", f"label={COMPOSE_PREFIX}project={project}")
        return self.inspect(kind, identifiers.split())

    def images(self):
        return [json.loads(line) for line in self.command(
            "image", "ls", "--no-trunc", "--format", "{{json .}}", "--filter", "reference=cabek-managed-*:*",
        ).splitlines()]


def owns_container(container, root):
    labels = container["Config"].get("Labels") or {}
    files = set((labels.get(COMPOSE_PREFIX + "project.config_files") or "").split(","))
    return bool(files and files <= {str(root / name) for name in ("compose.json", "candidate-compose.json")})


def declared_resources(definitions, project, section):
    declared = {}
    for definition in definitions:
        for key, settings in definition.get(section, {}).items():
            settings = settings or {}
            if not settings.get("external"):
                declared[settings.get("name", f"{project}_{key}")] = key
    return declared


def verify_resource(kind, resource, declared, owner, linked, previous_proof):
    name = resource["Name"]
    labels = resource.get("Labels") or {}
    if name not in declared or labels.get(COMPOSE_PREFIX + kind) != declared[name]:
        raise ValueError(f"Docker {kind} {name} is outside the saved project definitions.")
    identifier = resource["Id"] if kind == "network" else name
    fingerprint = resource["Id"] if kind == "network" else name + "@" + resource.get("CreatedAt", "")
    recorded = bool(kind == "network" or resource.get("CreatedAt")) and [identifier, fingerprint] in previous_proof
    own_label = labels.get(OWNERSHIP_LABEL)
    if (own_label and own_label != owner) or not (own_label == owner or name in linked or recorded):
        raise ValueError(f"Cannot verify ownership of Docker {kind} {name}. Nothing was deleted.")
    return identifier, fingerprint


def resource_links(containers):
    networks = set()
    volumes = set()
    for container in containers:
        networks.update((container.get("NetworkSettings", {}).get("Networks") or {}).keys())
        volumes.update(mount["Name"] for mount in container.get("Mounts", []) if mount["Type"] == "volume")
    return networks, volumes


def saved_image_tags(definitions, root):
    for definition in definitions:
        for service in definition.get("services", {}).values():
            build = service.get("build") or {}
            tag = service.get("image", "")
            context = build.get("context", "") if isinstance(build, dict) else build
            if IMAGE_PATTERN.fullmatch(tag) and context and Path(context).is_relative_to(root / "sources"):
                yield tag


def inventory_images(docker, definitions, root, foreign):
    used_ids = {container["Image"] for container in foreign}
    used_tags = {container["Config"].get("Image") for container in foreign}
    tags = set(saved_image_tags(definitions, root))
    removable = set()
    retained = set()
    for image in docker.images():
        tag = image["Repository"] + ":" + image["Tag"]
        if not IMAGE_PATTERN.fullmatch(tag):
            continue
        if tag not in tags:
            info = docker.inspect("image", [tag])[0]
            labels = info.get("Config", {}).get("Labels") or {}
            if labels.get(OWNERSHIP_LABEL) != installation_id(root):
                continue
        (retained if image["ID"] in used_ids or tag in used_tags else removable).add(tag)
    return tuple(sorted(removable)), tuple(sorted(retained))


def inventory_docker(docker, project, root, definitions, previous_proof):
    all_containers = docker.containers()
    station = [
        container for container in all_containers
        if (container["Config"].get("Labels") or {}).get(COMPOSE_PREFIX + "project") == project
    ]
    if any(not owns_container(container, root) for container in station):
        raise ValueError(f"Docker project {project} contains containers from a different Compose directory.")

    # With no saved Compose state, matching project names alone never authorize removal.
    if not definitions:
        actual = docker.project_resources("network", project) or docker.project_resources("volume", project)
        if station or actual:
            raise ValueError(f"Docker project {project} exists without this station's saved definitions.")
        return DockerInventory()

    station_ids = {container["Id"] for container in station}
    foreign = [container for container in all_containers if container["Id"] not in station_ids]
    linked_networks, linked_volumes = resource_links(station)
    foreign_networks, foreign_volumes = resource_links(foreign)
    owner = installation_id(root)
    networks = []
    volumes = []
    for kind, linked, shared, planned in (
        ("network", linked_networks, foreign_networks, networks),
        ("volume", linked_volumes, foreign_volumes, volumes),
    ):
        declared = declared_resources(definitions, project, kind + "s")
        for resource in docker.project_resources(kind, project):
            if resource["Name"] in shared or (kind == "network" and set(resource.get("Containers") or {}) - station_ids):
                raise ValueError(f"Docker {kind} {resource['Name']} is in use outside this station.")
            planned.append(verify_resource(kind, resource, declared, owner, linked, previous_proof))
    images, retained = inventory_images(docker, definitions, root, foreign)
    containers = [
        (container["Id"], (container["Config"].get("Labels") or {}).get(COMPOSE_PREFIX + "service", ""))
        for container in station
    ]
    return DockerInventory(tuple(sorted(containers)), tuple(sorted(networks)), tuple(sorted(volumes)), images, retained)


def remove_docker_resources(docker, inventory):
    # Compose shares the gateway namespace with the application containers.
    for services in (lambda name: name not in ("gateway", "database"), lambda name: name == "gateway", lambda name: name == "database"):
        identifiers = [identity for identity, name in inventory.containers if services(name)]
        if identifiers:
            docker.command("container", "rm", "--force", *identifiers, timeout=120)
    for kind, resources in (("network", inventory.networks), ("volume", inventory.volumes)):
        for identifier, _ in resources:
            docker.command(kind, "rm", identifier)
    for tag in inventory.images:
        docker.command("image", "rm", tag, timeout=120)
