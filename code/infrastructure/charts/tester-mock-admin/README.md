# Tester mock admin interceptor

The official tester sends credential-free admin requests and numeric schema
versions. PVMBG requires a bearer token and accepts `enabled` or `mode` bodies.
This infrastructure adapter bridges those contracts without changing PVMBG.

Only the interceptor Service carries `role=mock`. It forwards POST requests to
`/admin/schema-version` and `/admin/outage`, injecting `PVMBG_TOKEN` from the
existing `aat-runtime` Secret. Version 1 becomes `{"enabled":false}` and version
2 becomes `{"enabled":true}`. The exam's version 3 becomes
`{"mode":"rename_field"}`, exercising PVMBG's existing breaking-schema mode.
Other versions and mixed forms are rejected.
Existing `enabled`/`mode` payloads pass through. Data routes are never proxied.

Only direct TCP peers in `allowedNodeIPs` may use admin routes. The official
tester uses host networking; forwarded headers are ignored. This trusts every
process at those node IPs, rather than authenticating an individual tester pod.
Update the explicit IP list for a different VM network. The interceptor Service
is ClusterIP only; no public route is created. PVMBG authentication is unchanged.

K3s may masquerade host-networked ClusterIP traffic to node overlay addresses.
The lab allowlist therefore also contains the Flannel interface (pod CIDR base)
and CNI gateway (base + 1) for each node's current pod CIDR: `10.42.0.0/24`,
`10.42.2.0/24`, and `10.42.3.0/24`. These are six individual interface addresses,
not permission for the entire pod networks. Recheck `kubectl get nodes -o
custom-columns=NAME:.metadata.name,PODCIDR:.spec.podCIDR` and node interfaces if
nodes are recreated. With the interceptor on worker-2, live requests from the
three testers arrived as `10.42.0.0`, `10.42.2.0`, and `10.42.3.1`.

Argo CD installs the chart through `aat-tester-mock-admin-dev`. After merging,
sync `dev-apps`, `aat-pvmbg-dev`, and `aat-tester-mock-admin-dev`; ensure that
`kubectl get svc -n sistem-informasi-kebencanaan-bnpb -l role=mock` returns only
`tester-mock-admin` before rerunning p3. No PVMBG image rebuild is required.

Validation:

```bash
python3 -m unittest discover -s code/infrastructure/tests -p test_tester_mock_admin.py
helm lint code/infrastructure/charts/tester-mock-admin
```
