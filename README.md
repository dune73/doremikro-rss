# Do Re Mikro — unofficial RSS feed

An unofficial rolling feed of a configurable number of the newest dated Do Re Mikro broadcasts listed on the [BR Kinder homepage](https://www.br.de/kinder/hoeren/doremikro/index.html). MP3 files remain on BR's servers. No audio is copied or stored in GitHub. Check BR's terms and applicable rights before distributing the feed publicly; this project is not affiliated with BR.

## Publish with GitHub Pages

1. Create a public repository named `doremikro-rss` at https://github.com/new. Choose an empty repository, without an initial README.
2. Unzip the downloaded project. Upload its contents (not the enclosing folder), including the hidden `.github/workflows/publish.yml` file. You can use GitHub Desktop, the command line below, or GitHub's web editor. If using the web interface, create `.github/workflows/publish.yml` by entering that full path in **Add file → Create new file**; do the same for `tests/test_feed.py` if your upload omits it. Keep `update_feed.py`, `requirements.txt`, and `README.md` at the repository root. Use the default branch `main`.
3. On the repository's **Settings → Pages → Build and deployment → Source**, select **GitHub Actions**. If a run started before you enabled Pages, run it again.
4. In **Actions → Update and publish Do Re Mikro RSS**, select **Run workflow** on `main`. If the Actions tab prompts you to enable workflows, enable them first. Wait for both build and deploy jobs to succeed. No tokens or API keys need to be created by you. The workflow uses the repository's built-in `GITHUB_TOKEN` to commit updated XML; it requires permission to write repository contents. Do not protect `main` against these bot commits, or remove the commit step if you prefer a deployment-only workflow.
5. Open `https://YOUR-USERNAME.github.io/doremikro-rss/feed.xml` (replace `YOUR-USERNAME`). Add that URL in your podcast app's Add by URL option. GitHub's Pages settings also show the actual base URL.

### Command line alternative for step 2

In the extracted directory containing `update_feed.py`, after creating the empty repo:

```sh
git init -b main
git add .
git commit -m "Create dynamic Do Re Mikro RSS"
git remote add origin https://github.com/YOUR-USERNAME/doremikro-rss.git
git push -u origin main
```

Use your GitHub login or credential manager when prompted. Alternatively, use GitHub Desktop to publish the directory as a public repo.

## Automation

- Checks at 05:23 UTC each day (06:23 in Swiss winter; 07:23 in summer). Runs may be delayed by GitHub.
- Finds dated episode links on the BR homepage, deduplicates and sorts them by broadcast date, and selects the configured number (default three). These are the latest *listed* full broadcasts, not necessarily all radio broadcasts.
- Fetches each episode page and finds direct BR MP3 URLs. Reads exact byte lengths from HTTP HEAD or Range response headers, without downloading the full audio.
- Generates RSS 2.0 with stable GUIDs based on the BR episode page URL, original audio links, broadcast dates (midnight Berlin time), basic descriptions, and the actual feed URL. Commits only when feed content changes and deploys only the `site` directory.
- If fetching fails, fewer than the requested number of episodes can be identified, audio sizes cannot be verified, or the source appears older than the existing feed, the run fails before publishing. The previously deployed feed remains online.
- If BR changes its HTML layout or removes its downloads, the parser may need adjustment. BR can remove older audio, and the feed cannot guarantee their continued availability. Some podcast apps retain older items locally.
- GitHub may automatically disable scheduled workflows after 60 days of repository inactivity in public repositories. Re-enable from Actions if needed. See https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows.

## Configure episode count

- Permanent setting: **Settings → Secrets and variables → Actions → Variables → New repository variable**. Name it `EPISODE_COUNT` and set a positive integer (for example `5`). Daily, push-triggered and manual runs without an override use this variable; if unset, the default is `3`.
- One-time override: **Actions → Update and publish Do Re Mikro RSS → Run workflow**. Enter a positive integer in `episode_count` or leave it blank to use the repository setting. The next scheduled run reverts to the repository setting.
- Locally, pass `--episodes N` to `update_feed.py` (default `3`).
- The count is exact, not an archive search: if fewer dated episodes are listed on the BR homepage, the update fails and keeps the last working feed. Reduce the count if necessary.

## Test locally

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python update_feed.py --feed-url https://YOUR-USERNAME.github.io/doremikro-rss/feed.xml --episodes 3
```

The unit tests use synthetic HTML and mock HTTP responses, not live BR requests. The first GitHub Actions run is the live integration test. The generated file is `site/feed.xml` and is not bundled as a seed because the original static feed had estimated enclosure sizes.

Troubleshooting: open the failed run in Actions and inspect the **Fetch and validate latest episodes** step. If you see a Pages permission error, ensure Pages uses GitHub Actions. If the commit step fails with permission denied, verify repo policy allows the workflow's `contents: write` permission and bot commits to `main`.
