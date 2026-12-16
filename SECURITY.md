# Security policy

## Reporting a vulnerability

Please do not open a public issue for a security problem. [Report it privately on GitHub](https://github.com/spenceclark/kube-scryer/security/advisories/new) instead. Only the maintainers can see the report.

Say what you did, what happened and which version or commit you used. Leave out real tokens, kubeconfigs and cluster data.

## Supported versions

KubeScryer is at an early stage. Only the latest code on `main` gets security fixes.

## What counts

Reports are especially welcome about ways to:

- get a Secret value to the model, the disk or the screen
- make KubeScryer change something in a cluster
- read a cluster or namespace that was not chosen, or something turned off in Settings
- reach the local server from another website
- send cluster data anywhere other than the configured model provider, or the trace endpoint if one is set

Some limits are known and described under [Security and privacy](README.md#security-and-privacy). For example, chats and cluster tokens are stored unencrypted on your computer, and the redaction of credentials in logs and other text is best effort.
