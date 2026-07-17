#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
JOBS="${NPROC:-4}"
CLEAN=0

usage() {
  cat <<'EOF'
Usage: ./build_mfem_tpl.sh [options]

Build the pinned MFEM submodule for the CPU paper environment.

Options:
  -j, --jobs N  Parallel build jobs (default: NPROC or 4).
  --clean        Remove the MFEM CPU build and install directories first.
  --no-clean     Reconfigure and continue the existing build (default).
  -h, --help     Show this help.
EOF
}

while (($#)); do
  case "$1" in
    -j|--jobs)
      [[ $# -ge 2 ]] || { echo "ERROR: $1 requires a value" >&2; exit 2; }
      JOBS="$2"
      shift
      ;;
    --clean) CLEAN=1 ;;
    --no-clean) CLEAN=0 ;;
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

SPACK_ENV="${DG_IGR_SPACK_ENV:-${SCRIPT_DIR}/spack-envs/cpu}"
MFEM_SRC="${MFEM_SRC:-${SCRIPT_DIR}/tpl/mfem}"
MFEM_BUILD="${MFEM_BUILD:-${MFEM_SRC}/build-cpu}"
MFEM_INSTALL="${MFEM_INSTALL:-${MFEM_SRC}/install-cpu}"
EXPECTED_MFEM_COMMIT="d9d6526cc1749980a2ba1da16e2c1ca1e07d82ec"

[[ -f "${MFEM_SRC}/CMakeLists.txt" ]] || {
  echo "ERROR: MFEM submodule is missing; run git submodule update --init." >&2
  exit 2
}
actual_mfem_commit="$(git -C "${MFEM_SRC}" rev-parse HEAD)"
[[ "${actual_mfem_commit}" == "${EXPECTED_MFEM_COMMIT}" ]] || {
  echo "ERROR: MFEM is ${actual_mfem_commit}; expected ${EXPECTED_MFEM_COMMIT}." >&2
  exit 3
}

SPACK_VIEW="${SPACK_ENV}/.spack-env/view"
[[ -d "${SPACK_VIEW}" ]] || {
  echo "ERROR: Spack view is missing at ${SPACK_VIEW}" >&2
  exit 3
}
export PATH="${SPACK_VIEW}/bin:${PATH}"
export LD_LIBRARY_PATH="${SPACK_VIEW}/lib:${SPACK_VIEW}/lib64${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"

spack_location() {
  spack -e "${SPACK_ENV}" location -i "$1"
}

CMAKE_BIN="$(spack_location cmake)/bin/cmake"
MPI_PREFIX="$(spack_location openmpi)"
HYPRE_PREFIX="$(spack_location hypre)"
METIS_PREFIX="$(spack_location metis)"

if ((CLEAN)); then
  rm -rf "${MFEM_BUILD}" "${MFEM_INSTALL}"
fi

configure_args=()
if ((CLEAN)); then
  configure_args+=(--fresh)
fi
"${CMAKE_BIN}" "${configure_args[@]}" -S "${MFEM_SRC}" -B "${MFEM_BUILD}" \
  -DCMAKE_BUILD_TYPE="${CMAKE_BUILD_TYPE:-Release}" \
  -DCMAKE_INSTALL_PREFIX="${MFEM_INSTALL}" \
  -DCMAKE_CXX_COMPILER="${MPI_PREFIX}/bin/mpicxx" \
  -DMFEM_USE_MPI=YES \
  -DMFEM_USE_CUDA=OFF \
  -DMFEM_USE_OPENMP=OFF \
  -DMFEM_USE_METIS=ON \
  -DMFEM_ENABLE_BENCHMARKS=OFF \
  -DMFEM_ENABLE_EXAMPLES=OFF \
  -DMFEM_ENABLE_MINIAPPS=OFF \
  -DMFEM_ENABLE_TESTING=OFF \
  -DHYPRE_DIR="${HYPRE_PREFIX}" \
  -DMETIS_DIR="${METIS_PREFIX}"
"${CMAKE_BIN}" --build "${MFEM_BUILD}" -j"${JOBS}"
"${CMAKE_BIN}" --install "${MFEM_BUILD}"

MFEM_CONFIG="${MFEM_INSTALL}/lib/cmake/mfem/MFEMConfig.cmake"
[[ -f "${MFEM_CONFIG}" ]] || {
  echo "ERROR: MFEMConfig.cmake was not installed at ${MFEM_CONFIG}" >&2
  exit 3
}
grep -Fq 'set(MFEM_USE_CUDA OFF)' "${MFEM_CONFIG}" || {
  echo "ERROR: installed MFEM unexpectedly reports CUDA support." >&2
  exit 3
}

echo "[mfem] complete: commit=${actual_mfem_commit} config=${MFEM_CONFIG}"
