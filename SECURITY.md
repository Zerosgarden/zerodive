# Security

This app can see your screen and press keys and buttons for you, so safety bugs matter more than usual.

**Please report vulnerabilities privately** through GitHub: *Security → Report a vulnerability* on this repository.
Do not open a public issue for them. Include what an attacker controls (a web page on screen, another local
process, a file …), what the assistant then does, and the app version.

In scope, for example:
- making the assistant click buy/pay buttons, or send/delete/sign in without the user's own consent
- typing into password fields, acting on blocked sites, running commands in a terminal
- making typed text or keys land in an app other than the one whose field the assistant clicked
- reaching the local control server without the per-launch token, or from a web page
- leaking the API key, screenshots or what the user said

How the safety rules work is described in the README (*Safety*) and in `docs/ARCHITECTURE.md`.
