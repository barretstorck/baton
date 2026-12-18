# Sourced by bin/baton and scripts/test; not a command. Uses only shell builtins.
# baton_python prints the first interpreter that is Python 3.11 or newer: $BATON_PYTHON, then each
# python3 on PATH in order, then the versioned names. Returns 1, printing nothing, when none is.
baton_new_enough() {
  [ -n "$1" ] && "$1" -I -S -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null
}
baton_python() {
  if baton_new_enough "$BATON_PYTHON"; then
    printf '%s\n' "$BATON_PYTHON"
    return 0
  fi
  _baton_rest=$PATH:
  while [ -n "$_baton_rest" ]; do
    _baton_dir=${_baton_rest%%:*}
    _baton_rest=${_baton_rest#*:}
    if [ -x "${_baton_dir:-.}/python3" ] && baton_new_enough "${_baton_dir:-.}/python3"; then
      printf '%s\n' "${_baton_dir:-.}/python3"
      return 0
    fi
  done
  for _baton_name in python3.11 python3.12 python3.13 python3.14 python3.15 python3.16; do
    if _baton_found=$(command -v "$_baton_name") && baton_new_enough "$_baton_found"; then
      printf '%s\n' "$_baton_found"
      return 0
    fi
  done
  return 1
}
