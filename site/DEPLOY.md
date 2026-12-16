# Deploying the docs site

The site will be served at https://soundmodule.mitchschwartz.co. Cloudflare Workers Builds deploys it from this repo: Worker `mpe-sound-module-docs`, static assets only (no script), from `site/dist/`. The Worker's settings are in `wrangler.jsonc` at the top of the repo, so the Workers Builds root directory stays empty.

`npm run build` generates the `mpe.env` reference page from `config/mpe.env.example`, then builds the site. A broken internal link fails the build, and a failed build leaves nothing to deploy, so the last good version stays live.

No Cloudflare token goes in GitHub or on disk. Workers Builds holds its own connection to GitHub. The GitHub workflow `.github/workflows/docs-site.yml` only checks that the site builds; it never deploys.

`wrangler.jsonc` has no `account_id`, because this repo is public. Workers Builds deploys to the account it runs in.

## 1. Workers Builds settings

Worker `mpe-sound-module-docs` → **Settings** → **Build**, connected to `MitchSchwartz/MPE-Sound-Module`:

The production and preview tabs each keep their own copy of these settings: enter them in both. If a build keeps running with old settings after saving, disconnect the repo and connect it again.

| Setting | Value |
|---|---|
| Production branch | `main` |
| Root directory | empty (the repo root) |
| Build command | `npm ci --prefix site && npm run build --prefix site` |
| Deploy command | `npx wrangler deploy` (Cloudflare's default; leave it) |
| Builds for non-production branches | On |
| Non-production branch deploy command | `npx wrangler preview` (Cloudflare's default; leave it) |
| Build variable | `SKIP_DEPENDENCY_INSTALL` = `1` (otherwise Cloudflare sees the appliance's `requirements.txt` at the repo root and tries to pip-install it; the build command installs the site's own packages) |
| Build watch paths: include | `site/*, config/mpe.env.example` |
| Build watch paths: exclude | Cloudflare's pre-filled defaults are fine |

Node comes from `.node-version` at the repo root (24, the same as `site/.node-version`). Wrangler is pinned in `site/package.json` for local use; the Cloudflare build supplies its own for the deploy step.

The watch paths matter: without them, every push to the repo (appliance code included) would build the site. `config/mpe.env.example` is there because the reference page is built from it.

## 2. One-time setup

Mitch does these once, in the Cloudflare dashboard, on the account that holds the `mitchschwartz.co` zone:

1. **Create the Worker from the repo.** **Workers & Pages** → **Create** → **Import a repository** → `MitchSchwartz/MPE-Sound-Module`. Name it `mpe-sound-module-docs` (it must match `name` in `wrangler.jsonc`), then enter the settings in section 1.
2. **Attach the custom domain.** The first production deploy from `main` creates it from the `routes` entry in `wrangler.jsonc`. If it doesn't, add it by hand: Worker → **Settings** → **Domains & Routes** → **Add** → **Custom domain** → `soundmodule.mitchschwartz.co`.
3. **Check workers.dev is off.** `"workers_dev": false` keeps production on the custom domain only. Preview URLs stay on, so each branch build gets its own `workers.dev` address.
4. **Spot-check.** The home page, one page per section, search, and the `mpe.env` page.

Until the site's source reaches `main`, there is nothing to deploy to production; branch builds will still upload preview versions.
