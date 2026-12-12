#!/usr/bin/env bash
# Add current user to the docker group so Docker commands work without sudo.
# Usage: sudo ./setup-docker-group.sh [username]
#   If no username given, uses the current (non-root) user.

set -e

# Must run as root
if [ "$(id -u)" -ne 0 ]; then
    echo "ERROR: Run with sudo:  sudo $0"
    exit 1
fi

# Determine target user
TARGET_USER="${1:-${SUDO_USER:-$(logname 2>/dev/null)}}"
if [ -z "$TARGET_USER" ] || [ "$TARGET_USER" = "root" ]; then
    echo "ERROR: Provide a username:  sudo $0 <username>"
    exit 1
fi

# Check user exists
if ! id "$TARGET_USER" &>/dev/null; then
    echo "ERROR: User '$TARGET_USER' does not exist."
    exit 1
fi

# Create docker group if missing
if ! getent group docker &>/dev/null; then
    echo "Creating docker group..."
    groupadd docker
fi

# Add user to docker group
if groups "$TARGET_USER" | grep -q '\bdocker\b'; then
    echo "User '$TARGET_USER' is already in the docker group."
else
    usermod -aG docker "$TARGET_USER"
    echo "Added '$TARGET_USER' to the docker group."
fi

# Verify
echo ""
echo "Current groups for $TARGET_USER:"
groups "$TARGET_USER"
echo ""
echo "NOTE: Log out and back in for the group change to take effect."
echo "      Or run commands with:  sg docker -c \"docker ps\""
