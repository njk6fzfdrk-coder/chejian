"""Put both sides of a synthetic reachability control within the test project's ownership."""
import json
import secrets

from environment import wait_for


def verify_networks(project):
    nonce = secrets.token_hex(12)
    owner = "com.docker.compose.project=" + project.name
    witness_net = project.docker("network", "create", "--internal", "--label", owner,
                                 project.name + "-witness-" + nonce).stdout.decode().strip()
    peer_id = None
    services = []
    options = ["--pull=never", "--label", owner, "--cap-drop=ALL", "--read-only",
               "--security-opt=no-new-privileges"]
    probe = ["node", "tests/b0/network-probe.mjs"]
    try:
        alias = "witness-" + nonce
        peer_id = project.docker("run", "-d", *options, "--network", witness_net,
                                 "--network-alias", alias, project.image, *probe, "serve", nonce).stdout.decode().strip()
        endpoint = json.loads(project.docker("inspect", peer_id).stdout)[0]["NetworkSettings"]["Networks"]
        address = next(iter(endpoint.values()))["IPAddress"]
        def positive():
            return project.docker("run", "--rm", *options, "--network", witness_net, project.image,
                                  *probe, "allow", nonce, address, alias, check=False).returncode == 0
        wait_for(positive, 15, "synthetic network control is unavailable")
        for service in ("api", "worker", "db"):
            cid = project.compose("ps", "-q", service).stdout.decode().strip()
            project.docker("run", "--rm", *options, "--network", "container:" + cid,
                           project.image, *probe, "deny", nonce, address, alias)
            services.append(service)
        return {"reachable_control": True, "isolated_services": services, "probes": ["peer-ip", "peer-name", "external-DNS"]}
    finally:
        if peer_id:
            project.docker("rm", "-f", peer_id)
        project.docker("network", "rm", witness_net)
