"""Fixed adapter executed by Spack 0.23.1's Python, never an HTTP code endpoint.

Only package metadata and spec policy checks require Spack's Python parser.
Request data is JSON in the private workspace; it is never evaluated as code.
"""

import json
import sys

import spack.environment
import spack.repo
import spack.spec
import spack.store

with open("inspection.json") as stream:
    request = json.load(stream)

if request["action"] == "solver":
    import clingo  # noqa: F401 -- fail without any automatic installation

    result = {"ready": True}
elif request["action"] == "packages":
    # Listing every recipe builds the full provider index in a cold workspace.
    # Only inspect the administrator's approved roots for this endpoint.
    result = [name for name in request["names"] if not spack.repo.PATH.is_virtual_safe(name)]
elif request["action"] == "installations":
    # Query the configured store independently of the staged environment roots.
    with spack.store.STORE.db.read_transaction():
        result = [spec.node_dict_with_hashes() for spec in spack.store.STORE.db.query()]
elif request["action"] == "providers":
    result = sorted(
        {spec.name for spec in spack.repo.PATH.providers_for(spack.spec.Spec(request["virtual"]))}
    )
elif request["action"] == "package":
    package = spack.repo.PATH.get_pkg_class(request["name"])
    variants = []
    for when, definitions in package.variant_items():
        for name, variant in definitions.items():
            variants.append(
                {
                    "name": name,
                    "default": str(variant.default),
                    "values": str(variant.values),
                    "when": str(when),
                    "description": variant.description,
                }
            )
    result = {
        "name": request["name"],
        "versions": [str(v) for v in package.versions],
        "variants": variants,
        "conflicts": [
            {"constraint": str(key), "conditions": str(value)}
            for key, value in package.conflicts.items()
        ],
    }
elif request["action"] == "validate":
    roots = [spack.spec.Spec(value) for value in request["specs"]]
    if any(root.name not in request["allowed_roots"] for root in roots):
        sys.exit(2)
    result = {"valid": True}
elif request["action"] == "verify":
    environment = spack.environment.Environment(".")
    for _, root in environment.concretized_specs():
        if root.name not in request["allowed_roots"]:
            sys.exit(2)
        if str(root.target) not in request["targets"]:
            sys.exit(2)
        constraint = request["constraints"].get(root.name)
        if constraint and not root.satisfies(constraint):
            sys.exit(2)
    result = {"valid": True}
else:
    sys.exit(2)
print(json.dumps(result))
