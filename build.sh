#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
JOBS="${NPROC:-4}"
CLEAN=1
INSTALL_DEPS=1
RUN_TESTS=1
RUN_SMOKE=0
PORTABLE_ENV=""

usage() {
  cat <<'EOF'
Usage: ./build.sh [--cpu-only] [options]

Build the CPU-only paper reproduction environment, pinned MFEM, and miniapp.

Options:
  --cpu, --cpu-only  Select the supported CPU build (default).
  -j, --jobs N       Parallel build jobs (default: NPROC or 4).
  --clean            Rebuild MFEM and the app from clean caches (default).
  --no-clean         Reuse existing build and install directories.
  --no-deps          Do not run `spack install`.
  --no-tests         Do not run CTest after the build.
  --smoke            Run a short two-rank historical Sedov smoke test.
  --portable-env DIR Keep the generated Spack lock and view in DIR instead of
                     under the source tree.
  -h, --help         Show this help.

Environment overrides:
  DG_IGR_SPACK_ENV, CMAKE_BUILD_TYPE
EOF
}

while (($#)); do
  case "$1" in
    --cpu|--cpu-only) ;;
    -j|--jobs)
      [[ $# -ge 2 ]] || { echo "ERROR: $1 requires a value" >&2; exit 2; }
      JOBS="$2"
      shift
      ;;
    --clean) CLEAN=1 ;;
    --no-clean) CLEAN=0 ;;
    --no-deps) INSTALL_DEPS=0 ;;
    --no-tests) RUN_TESTS=0 ;;
    --smoke) RUN_SMOKE=1 ;;
    --portable-env)
      [[ $# -ge 2 ]] || { echo "ERROR: $1 requires a directory" >&2; exit 2; }
      PORTABLE_ENV="$2"
      shift
      ;;
    --gpu|--cuda-arch)
      echo "ERROR: this paper repository supports CPU reproduction only." >&2
      exit 2
      ;;
    -h|--help) usage; exit 0 ;;
    *) echo "ERROR: unknown option '$1'" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

[[ "${JOBS}" =~ ^[1-9][0-9]*$ ]] || {
  echo "ERROR: jobs must be a positive integer (got '${JOBS}')" >&2
  exit 2
}
command -v spack >/dev/null 2>&1 || {
  echo "ERROR: spack is unavailable; source Spack's setup-env.sh first." >&2
  exit 2
}

if [[ -n "${PORTABLE_ENV}" ]]; then
  [[ -z "${DG_IGR_SPACK_ENV:-}" ]] || {
    echo "ERROR: --portable-env and DG_IGR_SPACK_ENV are mutually exclusive." >&2
    exit 2
  }
  SPACK_ENV="$(mkdir -p "${PORTABLE_ENV}" && cd -- "${PORTABLE_ENV}" && pwd)"
  if [[ ! -f "${SPACK_ENV}/spack.yaml" ]]; then
    cp "${SCRIPT_DIR}/spack-envs/cpu/spack.yaml" "${SPACK_ENV}/spack.yaml"
  fi
  if [[ ! -f "${SPACK_ENV}/spack.lock" ]]; then
    echo "[build] concretizing a portable environment at ${SPACK_ENV}"
    spack -e "${SPACK_ENV}" concretize
  fi
  echo "[build] portable environment; archive ${SPACK_ENV}/spack.lock with run metadata"
else
  SPACK_ENV="${DG_IGR_SPACK_ENV:-${SCRIPT_DIR}/spack-envs/cpu}"
fi
[[ -f "${SPACK_ENV}/spack.yaml" ]] || {
  echo "ERROR: Spack environment is missing: ${SPACK_ENV}/spack.yaml" >&2
  exit 2
}
if [[ ! -f "${SPACK_ENV}/spack.lock" ]]; then
  echo "[build] concretizing CPU dependencies for this platform"
  spack -e "${SPACK_ENV}" concretize
fi

if ((INSTALL_DEPS)); then
  echo "[build] installing CPU dependencies"
  spack -e "${SPACK_ENV}" install
fi

SPACK_VIEW="${SPACK_ENV}/.spack-env/view"
[[ -d "${SPACK_VIEW}" ]] || {
  echo "ERROR: Spack view is missing at ${SPACK_VIEW}" >&2
  echo "       Run once without --no-deps." >&2
  exit 3
}
export PATH="${SPACK_VIEW}/bin:${PATH}"
export LD_LIBRARY_PATH="${SPACK_VIEW}/lib:${SPACK_VIEW}/lib64${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"

mfem_args=(--jobs "${JOBS}")
if ((CLEAN)); then
  mfem_args+=(--clean)
else
  mfem_args+=(--no-clean)
fi
DG_IGR_SPACK_ENV="${SPACK_ENV}" CMAKE_BUILD_TYPE="${CMAKE_BUILD_TYPE:-Release}" \
  "${SCRIPT_DIR}/build_mfem_tpl.sh" "${mfem_args[@]}"

CMAKE_BIN="$(spack -e "${SPACK_ENV}" location -i cmake)/bin/cmake"
MPI_PREFIX="$(spack -e "${SPACK_ENV}" location -i openmpi)"
MFEM_INSTALL="${SCRIPT_DIR}/tpl/mfem/install-cpu"
APP_BUILD="${SCRIPT_DIR}/build-cpu"
APP_INSTALL="${SCRIPT_DIR}/install-cpu"

if ((CLEAN)); then
  rm -rf "${APP_BUILD}" "${APP_INSTALL}"
fi

configure_args=()
if ((CLEAN)); then
  configure_args+=(--fresh)
fi
"${CMAKE_BIN}" "${configure_args[@]}" -S "${SCRIPT_DIR}" -B "${APP_BUILD}" \
  -DCMAKE_BUILD_TYPE="${CMAKE_BUILD_TYPE:-Release}" \
  -DCMAKE_CXX_COMPILER="${MPI_PREFIX}/bin/mpicxx" \
  -DCMAKE_INSTALL_PREFIX="${APP_INSTALL}" \
  -DMFEM_DIR="${MFEM_INSTALL}/lib/cmake/mfem"
"${CMAKE_BIN}" --build "${APP_BUILD}" -j"${JOBS}"
"${CMAKE_BIN}" --install "${APP_BUILD}"

if ((RUN_TESTS)); then
  CTEST_BIN="$(dirname -- "${CMAKE_BIN}")/ctest"
  "${CTEST_BIN}" --test-dir "${APP_BUILD}" --output-on-failure
fi

if ((RUN_SMOKE)); then
  exe="${APP_BUILD}/examples/sedov_taylor_blast/sedov_taylor_blast"
  "${MPI_PREFIX}/bin/mpirun" -np 2 "${exe}" \
    -no-glvis -no-vtk -rs 0 -rp 0 -o 1 -tf 1.0e-4 -c 0.25 \
    -ca 5.0 -is L2 -ig L2 \
    -ils cg -ipc boomeramg -irtol 1.0e-6 -iatol 0 -imaxit 1000
fi

echo "[build] complete: profile=cpu build=${APP_BUILD} install=${APP_INSTALL}"
