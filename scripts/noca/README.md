# NOCA visual verification on KVM

Run `scripts/noca-visual-smoke OUTPUT.png` on the KVM host to capture the reference application. Pass `--guest-script open-app.sh` to launch a different application installed in the guest. The script runs with Bash as the guest's `ubuntu` user and should open an X11 window. The runner captures the first desktop after a window opens. Application dependencies belong in the base image.

The host needs QEMU, `qemu-img`, `cloud-localds`, systemd, access to `/dev/kvm`, and permission to run `sudo -n systemd-run`. The default base path is `$XDG_DATA_HOME/kstack/noca/base.raw`, with `~/.local/share` as the default data home. Use `--base` for another local raw image.

Prepare the base from an Ubuntu 24.04 x86-64 cloud image. Install `xserver-xorg-core`, `xserver-xorg-video-dummy`, `openbox`, `xauth`, `x11-utils`, `xterm`, `dbus-x11`, `at-spi2-core`, and `gir1.2-atspi-2.0`. Verify the released NOCA Linux controller package against its published checksum and install `computer_controller` at `/opt/noca-pilot/computer_controller`. Shut down the guest before converting the disk to a sparse raw base. Keep the base read-only.

Each run boots a fresh copy-on-write disk with one vCPU, 896 MiB of guest RAM and no virtual network interface. A transient systemd unit limits host CPU use to 75% of a core and caps host memory at 1,280 MiB with no swap. Startup requires at least 1,664 MiB of available host memory, leaving 384 MiB of headroom even at the unit limit. The unit stops the guest after at most five minutes of running, plus the stop timeout. The PNG crosses a virtio serial port, and the session disk is deleted on exit. Use `sudo journalctl -u kstack-noca-visual-smoke` for guest logs.

## Splicedock

Install `noca-remote-desktop` beside `noca-visual-smoke` in the KVM user's `~/.local/share/kstack/noca` directory. Put any additional operator-owned scenario scripts in its `scenarios` subdirectory as `<scenario>.sh`. Each script opens an X11 application installed in the base image. Scenario names use lowercase letters, digits and hyphens. The built-in `smoke` scenario opens the reference application.

The Splicedock chart exposes both tools to `workspace` and to authenticated clients on the dedicated `remote-desktop` profile.

1. Call `remote_desktop__capture` with `{"scenario":"smoke"}` and keep the returned `capture_id`. When the host reports `busy`, wait for its suggested delay before starting again.
2. Call `remote_desktop__get_capture` with that ID after `retry_after_seconds`. A ready result contains a native MCP image and the capture ID. Poll again at the suggested delay while the status is pending.

Captures are stored on the KVM host for up to 24 hours within a 32-result retention limit. Treat capture IDs as shareable handles to the image. Share one only with agents that should see that image. To check the host directly, run `noca-remote-desktop start smoke` and then `noca-remote-desktop get CAPTURE_ID`. The latter returns the PNG as Base64 when ready. Check `sudo journalctl -u kstack-remote-desktop-capture` for worker failures.
