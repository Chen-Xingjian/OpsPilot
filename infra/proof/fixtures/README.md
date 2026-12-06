# Mock fixtures only

Every identity, repository, certificate, network ID, image digest and commit in
this directory is synthetic. The all-zero digests do not identify a built image
or a published commit. The files test input validation and rendering only.
Never use these fixtures for a cloud plan, apply, Helm install or Argo sync.

Actual inputs must be obtained and approved separately, including the private
operator path, target account, issued certificate, immutable amd64 image and
reviewed Git commit. The test data grants no execution authority.
