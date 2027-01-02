# docs/ (build output, not stored on main)

The website is built into this folder by `scripts/build_site.py`, but the built
pages are NOT committed to `main`. They are published as a single commit on the
`site` branch (replaced on every publish), which GitHub Pages serves.

- `bash scripts/site_branch.sh restore` puts the live site here before a build.
- `bash scripts/site_branch.sh publish "msg"` replaces the `site` branch.
- Social-media images in `docs/social` are deleted 30 days after they first appear
  (`scripts/prune_social.py`); the posts themselves stay on the social networks.
