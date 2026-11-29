"""Read the synthesized CDK cloud assembly and resolve its CloudFormation intrinsics.

The emulator suite builds the emulated application from what CDK synthesizes rather than from
hand-written fixtures, so the state machine definition, IAM policies, Lambda handlers and
environment variables it runs are the ones a deploy would ship. Only the intrinsics these
templates use are supported; anything else raises, so template drift breaks the suite loudly
instead of silently diverging from what is deployed.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ACCOUNT_ID = "000000000000"


class UnresolvableError(LookupError):
    """Raised for an intrinsic or resource reference the emulated application cannot resolve."""


@dataclass(frozen=True)
class Stack:
    """One synthesized CloudFormation stack of the assembly."""

    name: str
    template: Mapping[str, Any]
    assets: Mapping[str, Any]
    assembly_dir: Path

    @property
    def resources(self) -> Mapping[str, Mapping[str, Any]]:
        resources: Mapping[str, Mapping[str, Any]] = self.template.get("Resources", {})
        return resources

    def resources_of_type(self, resource_type: str) -> Iterator[tuple[str, Mapping[str, Any]]]:
        for logical_id, resource in self.resources.items():
            if resource["Type"] == resource_type:
                yield logical_id, resource

    def file_asset(self, code: Mapping[str, Any]) -> Path:
        """Directory CDK staged for a zip-packaged Lambda's ``Code`` (S3Key ``<hash>.zip``)."""
        asset_hash = str(code["S3Key"]).removesuffix(".zip")
        path = str(self.assets["files"][asset_hash]["source"]["path"])
        return (self.assembly_dir / path).resolve()

    def image_asset(self, code: Mapping[str, Any]) -> Path:
        """Build context directory CDK staged for an image-packaged Lambda's ``Code``."""
        image_uri = code["ImageUri"]
        if isinstance(image_uri, Mapping):
            image_uri = image_uri["Fn::Sub"]
        asset_hash = str(image_uri).rsplit(":", 1)[1]
        source = self.assets["dockerImages"][asset_hash]["source"]
        return (self.assembly_dir / str(source["directory"])).resolve()


class CloudAssembly:
    """The stacks ``cdk synth -c namespace=<namespace>`` wrote for one stage."""

    def __init__(self, cdk_out: Path, namespace: str) -> None:
        self.namespace = namespace
        assembly_dir = cdk_out / f"assembly-{namespace}"
        manifest_path = assembly_dir / "manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"No synthesized assembly at {manifest_path}")
        manifest = json.loads(manifest_path.read_text())
        self.stacks: dict[str, Stack] = {}
        for artifact_id, artifact in manifest["artifacts"].items():
            if artifact["type"] != "aws:cloudformation:stack":
                continue
            properties = artifact["properties"]
            assets_path = assembly_dir / f"{artifact_id}.assets.json"
            self.stacks[properties["stackName"]] = Stack(
                name=properties["stackName"],
                template=json.loads((assembly_dir / properties["templateFile"]).read_text()),
                assets=json.loads(assets_path.read_text()) if assets_path.is_file() else {},
                assembly_dir=assembly_dir,
            )

    def stack(self, kind: str) -> Stack:
        """The stack for one application component, e.g. ``stack("Orchestration")``."""
        return self.stacks[f"AiDiplomacy-{kind}-{self.namespace}"]


@dataclass
class PhysicalResource:
    """What an emulated resource answers for ``Ref`` and ``Fn::GetAtt``."""

    ref: str
    attributes: dict[str, str] = field(default_factory=dict)


class Resolver:
    """Resolve template values against the resources created in the emulator.

    ``physical`` maps ``(stack name, logical id)`` to the emulated resource and is filled in as
    the application is created; a reference to a resource that was never created raises.
    """

    def __init__(self, assembly: CloudAssembly, region: str) -> None:
        self.assembly = assembly
        self.region = region
        self.physical: dict[tuple[str, str], PhysicalResource] = {}

    def register(self, stack: Stack, logical_id: str, resource: PhysicalResource) -> None:
        self.physical[(stack.name, logical_id)] = resource

    def resolve(self, stack: Stack, value: Any) -> Any:
        if isinstance(value, list):
            return [self.resolve(stack, item) for item in value]
        if not isinstance(value, Mapping):
            return value
        if len(value) == 1:
            ((key, argument),) = value.items()
            if key == "Ref":
                return self._ref(stack, argument)
            if key == "Fn::GetAtt":
                return self._get_att(stack, argument[0], argument[1])
            if key == "Fn::Join":
                separator, parts = argument
                return separator.join(str(self.resolve(stack, part)) for part in parts)
            if key == "Fn::GetStackOutput":
                producer = self.assembly.stacks[argument["StackName"]]
                output = producer.template["Outputs"][argument["OutputName"]]
                return self.resolve(producer, output["Value"])
            if key.startswith("Fn::"):
                raise UnresolvableError(f"Unsupported intrinsic {key} in {stack.name}")
        return {key: self.resolve(stack, item) for key, item in value.items()}

    def _ref(self, stack: Stack, name: str) -> str:
        pseudo = {
            "AWS::AccountId": ACCOUNT_ID,
            "AWS::Partition": "aws",
            "AWS::Region": self.region,
            "AWS::URLSuffix": "amazonaws.com",
        }
        if name in pseudo:
            return pseudo[name]
        return self._physical(stack, name).ref

    def _get_att(self, stack: Stack, logical_id: str, attribute: str) -> str:
        resource = self._physical(stack, logical_id)
        if attribute not in resource.attributes:
            raise UnresolvableError(f"{stack.name}/{logical_id} has no attribute {attribute}")
        return resource.attributes[attribute]

    def _physical(self, stack: Stack, logical_id: str) -> PhysicalResource:
        try:
            return self.physical[(stack.name, logical_id)]
        except KeyError:
            resource_type = stack.resources.get(logical_id, {}).get("Type", "unknown")
            raise UnresolvableError(
                f"{stack.name}/{logical_id} ({resource_type}) is not emulated"
            ) from None
