# Audit evidence

`evidence-20261201.json` contains the observations and source hashes from the audit of `31bcb27`.
Paths are expressed relative to each named repository. Test results were observed during that audit;
archiving them does not rerun or qualify a newer revision. The original report/script digests describe
the original artifacts before the handoff links were added.

`probes-20261201.py` is the original synthetic reproduction script, unchanged. It is not part of the
current regression suite. Several APIs and fixtures have since been replaced; use the historical
revision when reproducing its observations. The script prints observations rather than asserting that
defective behavior must persist.

From a checkout containing this documentation, reproduce in a new clone (`LIVE` is the live checkout, `BASELINE` a
new directory of your choosing):

```sh
git clone --no-hardlinks "$LIVE" "$BASELINE"
git -C "$BASELINE" switch --detach 31bcb273b36fc552acf3bab2761b74823b684b33
mkdir -p "$BASELINE/build/audit"
cp docs/audit/probes-20261201.py "$BASELINE/build/audit/probes.py"
cd "$BASELINE"
uv run python build/audit/probes.py
```

Use a fresh destination if it already exists. The packager fixtures need host `dtc`, `fdtput` and
`mkimage`. All probe inputs are synthetic; the probe uses a temporary private store and contacts no
controller. Current fixes belong in the ordinary unit tests, adapted to current APIs and asserting the
desired behavior. No firmware, settings, captures, binary wheel or unit identity is included here.
