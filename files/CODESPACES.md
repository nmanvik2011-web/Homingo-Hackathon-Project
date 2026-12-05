# Run Sketch Doctor from a phone with GitHub Codespaces

Codespaces gives you a Linux machine in the browser, so you can install
arduino-cli, run the checks and use the web UI without a computer. On a phone,
use the browser's "Desktop site" option. The editor is cramped but the terminal
works fine.

## One-time setup
1. On github.com, create a new **public** repository and tick "Add a README".
2. Add your API key as a secret: github.com/settings/codespaces, then
   **New secret**. Name it `ANTHROPIC_API_KEY`, paste your key, and give access
   to the new repository. Never put the key in a file or commit it.
3. In the repository, choose **Add file > Upload files**, upload
   `sketch-doctor.zip`, and commit.
4. Tap **Code > Codespaces > Create codespace on main** and wait for it to open.
5. In its terminal, unpack the project into the repository root and push it:

       python3 -m zipfile -e sketch-doctor.zip _x
       cp -r _x/sketch-doctor/. .
       rm -rf _x sketch-doctor.zip
       git add -A && git commit -m "Add Sketch Doctor" && git push

6. Install everything (arduino-cli, the AVR core, Python packages, then the tests):

       bash setup.sh

## Run it

    python3 -m sketch_doctor.check
    python3 -m sketch_doctor.eval --allow-install

`eval` saves its table to `RESULTS.md`; add `--runs 3` for a steadier success
rate. To use the web UI, run
`python3 -m sketch_doctor.web` and open the forwarded port 5000 when Codespaces
offers it.

## Notes
- Stop the codespace when you are done; the free monthly hours are limited.
- Later, reopen it from github.com/codespaces. After the push in step 5, new
  codespaces set themselves up using `.devcontainer/`.

## No terminal at all: run it with GitHub Actions
GitHub can run the check and the evaluation for you, with taps only.
1. Repository **Settings > Secrets and variables > Actions > New repository
   secret**: name `ANTHROPIC_API_KEY`, paste your key. (This is separate from
   the Codespaces secret.)
2. **Add file > Create new file**, name it `.github/workflows/real-run.yml`,
   paste the contents of that file from this project, and commit. (If you
   pushed the project already, the file is there and you can skip this.)
3. Open the **Actions** tab, choose **real-run**, tap **Run workflow**.
4. Open the finished run and read the **Summary** page: the setup check output
   and the results table.
