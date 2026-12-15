# Security policy

Report a vulnerability privately through the **Report a vulnerability** button on the repository's
[Security tab](https://github.com/aarajh/fehrist/security). Please don't open a public issue for it.

Only the latest release gets fixes. fehrist reads your catalog and, during `check`, runs read-only commands against
your hosts (`docker`, `ssh`, `psql` and `terraform show`), so the most relevant reports are ones where a crafted
catalog or config makes it run something else or write somewhere it should not.
