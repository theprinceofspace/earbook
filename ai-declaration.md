# AI declaration

Earbook started as a minimal prototype I hand-coded about six years ago. This public version was rebuilt with Claude, an AI assistant from Anthropic.

| Area | Level | Notes |
|---|---|---|
| Design | Pair | I decided what Earbook does and how it behaves; the architecture was worked out together with Claude. |
| Implementation | Generated | Claude wrote most of the code from my direction. |
| Testing | Generated | Claude wrote the automated tests. I test every change on my own server before release. |
| Documentation | Generated | README, changelog and comments, reviewed and edited by me. |
| Review | Generated | Code review and safety checks were done with Claude. |
| Deployment | Generated | Docker setup and GitHub Actions workflows. |

## Levels

- **Hint:** AI suggested a solution, a human did the task.
- **Assisted:** AI did part of a task, a human handled the bulk.
- **Pair:** roughly half human, half AI.
- **Generated:** a human prompted, AI generated.

Found a problem? Please [open an issue](https://github.com/theprinceofspace/earbook/issues).
