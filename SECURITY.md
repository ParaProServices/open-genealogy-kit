# Security

## Report a problem

Use the private form: open the **Security** tab of this repository and choose **Report a vulnerability**. Please do not open a public issue. Do not send real family files; a small invented GEDCOM file that shows the problem is enough.

## What the server does and does not protect

- Without `--online` it makes no network calls. With `--online`, `archives_query_public` sends the names that you search for to the archive that you choose.
- Over stdio it reads `.ged` and `.gedcom` files and Markdown folders that the client names. The client can be led by text from the web, so use `--allowed-dir` to limit it to one folder.
- The HTTP mode has no login. Every program on your computer can reach a loopback port. Before other computers may reach it, put a reverse proxy with TLS and a login in front of it. File paths are off in HTTP mode.
- Answers from an archive are marked as untrusted text. An assistant must not follow instructions in them.
