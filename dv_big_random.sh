#!/usr/bin/env bash
# TEST=nanhu_big_random_checked ITERATIONS=3 ./dv_big_random.sh
# TESTLIST=yaml/nanhu_directed.yaml TEST=all ./dv_big_random.sh
set -euo pipefail

repo_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
cd "$repo_dir"
python_bin=${PYTHON:-python3}
preflight=${DV_WORKFLOW_SKILL_HOME:-$HOME/.codex/skills/dv-workflow}/scripts/dv_preflight.py
testlist=${TESTLIST:-yaml/big_random_feature_matrix.yaml}
if [[ "$testlist" == *nanhu_directed.yaml ]]; then
  test_name=${TEST:-all}
  iterations=${ITERATIONS:-1}
else
  test_name=${TEST:-nanhu_big_random_boot_directed}
  iterations=${ITERATIONS:-10}
fi
start_seed=${START_SEED:-20261104}
iss_timeout=${ISS_TIMEOUT:-600}
cmp_opts=${CMP_OPTS-+define+NANHU_V5_1_SV48}
output=${OUT:-out/${test_name}_seed${start_seed}_$(date +%Y%m%d_%H%M%S)}
if [[ -e "$output" ]]; then
  printf 'Output already exists: %s\n' "$output" >&2
  exit 1
fi
args=(--target nanhu_v5_1 --testlist "$testlist" --test "$test_name" --simulator vcs
      --steps gen,gcc_compile,iss_sim --iss spike --iss_timeout "$iss_timeout"
      --iterations "$iterations" --batch_size 1 --start_seed "$start_seed" --output "$output")
if [[ -n "$cmp_opts" ]]; then
  args+=(--cmp_opts "$cmp_opts")
fi
"$python_bin" "$preflight" --repo "$repo_dir" "${args[@]}"
"$python_bin" run.py "${args[@]}" --gen_timeout 3600
