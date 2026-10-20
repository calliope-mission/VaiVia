# Shared by the infra scripts; source it, do not run it:
#   . "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

# The value of KEY in $ENV_FILE: the last assignment wins; quotes, a trailing
# comment and a Windows line ending are stripped. Empty when absent.
value() {
  grep -E "^$1=" "$ENV_FILE" | tail -n1 | cut -d= -f2- \
    | sed -e 's/[[:space:]]#.*$//' -e 's/^"//' -e 's/"$//' -e 's/\r$//' || true
}
