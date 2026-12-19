#!/usr/bin/env bash
set -euo pipefail

cat << 'EOF' > /etc/tmpfiles.d/rapl-read.conf
z /sys/class/powercap/intel-rapl:0/energy_uj 0444 root root -
EOF
systemd-tmpfiles --create /etc/tmpfiles.d/rapl-read.conf
chmod a+r /sys/class/powercap/intel-rapl:0/energy_uj
echo "Leitura do sensor RAPL liberada!"
