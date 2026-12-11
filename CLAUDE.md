# freehand-helper

This repository is public. Everything committed here (code, docs, comments, examples, commit messages) must be free
of personal information about the maintainer or their machines.

## No personal paths or information

Before every commit, check the staged diff and any new files for:

- local paths that carry a user or machine name: home folders, Windows profile paths, synced-drive folders, WSL
  `/mnt/c/Users/...` paths, scratch or temp paths from a session;
- names of people, usernames and email addresses (the copyright line in `LICENSE` and the repo's own GitHub URL are
  the exceptions);
- host names, SSH aliases, LAN IP addresses and other details of the maintainer's own network and machines;
- API keys, tokens and any content of `~/.freehand`, `~/.fhvm` or `~/.ssh`.

In docs and examples use neutral placeholders: `~/code/proj`, `C:\code\proj`, `/path/to/freehand-helper`,
`--host devbox`, `user@host`, `<name>`. Generic, well-known values (private address ranges, a default router
address used as an example) are fine.

A quick check before committing:

```bash
git diff --cached | grep -n -i -E '/(home|Users)/[a-z]|[A-Z]:\\Users\\|/mnt/[a-z]/Users/[^<]|@[a-z0-9-]+\.(com|net|org)|([0-9]{1,3}\.){3}[0-9]{1,3}'
```

Review every hit. If something personal is needed to test, keep it in the environment or outside the repo (for
example `FHVM_HOST`, `~/.ssh/config`), never in tracked files.
