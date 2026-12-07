# Bequiet hardware baseline

## Hardware identity

- **System:** Desktop workstation, Gigabyte X570 AORUS MASTER (AMI BIOS;
  installed version in `/sys/class/dmi/id/bios_version`).
- **CPU & memory:** AMD Ryzen 9 3950X (Zen 2, 16 cores / 32 logical CPUs),
  125 GiB RAM.
- **Graphics:** Dual NVIDIA GPUs—RTX PRO 2000 Blackwell (`10de:2d30`) and RTX
  6000 Ada (`10de:26b1`).
- **Networking & Bluetooth:** Intel Wi-Fi 6 AX200 (`8086:2723`, `iwlwifi`),
  Intel USB Bluetooth (`8087:0029`), Intel I211 1GbE (`8086:1539`, `igb`),
  Realtek RTL8125 2.5GbE (`10ec:8125`, `r8169`).
- **Audio:** AMD Starship/Matisse HD Audio (`1022:1487`, Realtek ALC1220 codec,
  `snd_hda_intel`) plus NVIDIA HDMI/DP audio (`10de:22eb`, `10de:22ba`).
- **Storage & sleep:** Three NVMe SSDs—WD_BLACK SN770 2 TB (`15b7:5017`),
  Samsung 980 1 TB (`144d:a809`), and Samsung 970 EVO 1 TB (`144d:a808`); two
  AMD FCH AHCI SATA controllers (`1022:7901`) with two 3 TB Seagate HDDs
  (`ST3000DM008`, `ST3000DM001`); `s2idle [deep]` sleep.

## Scoped exceptions

- **Portage profile (`agentoo:hosts/bequiet`, inherits `common`):** NVIDIA
  graphics (`nvidia-drivers` with open kernel modules required by Blackwell)
  and sbctl module signing (`MODULES_SIGN_*`); see `profiles/hosts/bequiet/`.
- **Custom kernel (`/etc/agentoo/kernel/hosts/bequiet.config`):** Sole host
  permitted to enable loadable modules (`CONFIG_MODULES=y`), paired with
  mandatory `MODULE_SIG_FORCE=y` so NVIDIA loads after real-root handoff while
  early-boot drivers stay built in.
- **Installed firmware (`/etc/agentoo/firmware/bequiet.list`):** Trimmed
  `linux-firmware` selection (AMD microcode comes from `linux-firmware`, not
  `intel-microcode`; NVIDIA GSP firmware is owned by `nvidia-drivers`).
- **Autologin GPU settle (`/etc/systemd/system/agentoo-bequiet-gpu-settle.service`,
  `/etc/systemd/system/getty@tty1.service.d/50-bequiet-gpu-settle.conf`):**
  Scoped with `ConditionHost=bequiet` so `tty1` autologin waits for `udev` to
  finish loading `nvidia-drm` and settling `/dev/dri/*` and `/dev/nvidia*`
  without adding boot delay on other hosts.
- **RTL8125 flow control (`/etc/systemd/network/70-bequiet-rtl8125.link`,
  `/etc/dhcpcd.enter-hook`):** Matches PCI `10ec:8125` (`r8169`) and disables
  `802.3x` RX/TX `PAUSE` advertisement while preserving `99-default.link`
  interface naming; the `dhcpcd` `CARRIER` hook re-triggers `udev` once per
  boot (`action=bind`) after `r8169` attaches its PHY in `rtl_open()`.

## Hardware quirks and negative findings

- **NVIDIA packaging ownership:** Gentoo's `x11-drivers/nvidia-drivers` owns
  the Nouveau blacklist, DRM modesetting defaults, and Dracut configuration—do
  not duplicate them in `/etc`.
- **Same-version kernel rebuilds:** Rebuilding the same `gentoo-kernel` version
  does not change `virtual/dist-kernel`'s subslot; explicitly rebuild
  `x11-drivers/nvidia-drivers` before rebooting (see
  [Bequiet modules and NVIDIA](../kernel.md#bequiet-modules-and-nvidia)).
- **Module signature inspection:** `kmod` built without OpenSSL prints empty
  `modinfo` signer fields even when PKCS#7 signatures are valid; verify kernel
  enforcement at boot via `/sys/module/module/parameters/sig_enforce`.
- **Autologin GPU race:** Because `nvidia-drm` loads asynchronously via `udev`
  after real-root handoff and takes ~1.8 s to initialize GSP firmware on both
  GPUs, fast `tty1` autologin can launch Hyprland before `/dev/dri/*` and
  `/dev/nvidia*` finish settling, aborting with `EGL_NOT_INITIALIZED`
  (`DRI2: failed to load driver`). Mitigated by `agentoo-bequiet-gpu-settle.service`.
- **RTL8125 `PAUSE`-frame flood on lockup:** With default `802.3x` flow control
  (`flow control rx/tx`), a host hard lockup leaves the RTL8125 RX FIFO
  undrained, causing the NIC MAC to flood `PAUSE` frames that starve the
  connected Ubiquiti U7 In-Wall's integrated switch buffers and knock the AP
  offline until `bequiet` is reset. Mitigated by `70-bequiet-rtl8125.link` plus
  `/etc/dhcpcd.enter-hook` (needed because `r8169` re-enables Pause
  advertisement when attaching its PHY on interface open).
- **Benign firmware note:** Optional `iwl-debug-yoyo.bin` is absent from broad
  `linux-firmware` and unnecessary.

## Peripheral and workflow notes

- Dual-boots Linux and Windows on separate drives with Secure Boot enabled.
- Binary fallback (`gentoo-kernel-bin`) is scoped to console/network recovery
  (NVIDIA and desktop graphics are outside the recovery requirement; see
  [kernel.md](../kernel.md#binary-fallback) and
  [secure-boot.md](../secure-boot.md)).
- Pending same-version rebuild and version-update checks live in
  [card 052](../../kanban/Backlog/052-native-kernel-maintenance-followups.md).
