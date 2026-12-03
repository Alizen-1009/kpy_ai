#!/usr/bin/env bash
set -eu
vol=/root/syf/data_yf
test "$(findmnt -n -T "$vol" -o TARGET)" = "$vol"
test "$(findmnt -n -T "$vol" -o FSTYPE)" = xfs
test "$(findmnt -n -T "$vol" -o UUID)" = 3200034b-d91e-41a7-955c-a8382e4dd1b8
findmnt -n -T "$vol" -o OPTIONS | grep -Eq '(^|,)rw(,|$)'
exec /usr/bin/rsync "$@"
