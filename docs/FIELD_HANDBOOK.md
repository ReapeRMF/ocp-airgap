# Air-Gapped OpenShift Bare-Metal Operator & Field Handbook

> **Zero-Git. Zero-Linux. Zero Internet Required.**  
> A calm, plain-English field guide to going from a prepared USB drive to a running OpenShift cluster on bare-metal servers—completely offline.

---

## Table of Contents

1. [What This Box Does (in 60 Seconds)](#what-this-box-does-in-60-seconds)
2. [Before You Start (Physical Checklist)](#before-you-start-physical-checklist)
3. [Step 1: Boot & Install the Bastion](#step-1-boot--install-the-bastion)
4. [Step 2: Check That Everything Is Green](#step-2-check-that-everything-is-green)
5. [Step 3: Discover Your Bare-Metal Servers](#step-3-discover-your-bare-metal-servers)
6. [Step 4: Configure & Launch the OpenShift Install](#step-4-configure--launch-the-openshift-install)
7. [No Working iLO / iDRAC? (Manual / PXE-Only Path)](#no-working-ilo--idrac-manual--pxe-only-path)
8. [Key URLs & Ports Reference](#key-urls--ports-reference)
9. [Glossary in Plain English](#glossary-in-plain-english)
10. ["If You See X, Do Y" Recovery Cards](#if-you-see-x-do-y-recovery-cards)

---

## What This Box Does (in 60 Seconds)

Setting up an enterprise Kubernetes platform (OpenShift) on physical servers with **no internet connection** usually takes days of command-line work. This kit turns that entire process into a guided, four-step workflow:

1. **You boot one "helper" computer (the Bastion)** from a prepared USB drive. It installs itself automatically—including all software packages, container images, network boot files, and a local web interface.
2. **You power on your physical target servers** on the same local network. They boot a tiny, temporary inspection image over the network (called **PXE**), read their own hardware details (CPU, memory, disks, network cards, and serial number), and report automatically to the Bastion.
3. **You open the Bastion's Web UI** (`https://edge.example.internal:3003`) in any browser on your local network. Your servers appear automatically—**no typing MAC addresses by hand**.
4. **You assign each server's role, disk, and network**, review the summary, and launch the OpenShift installation right from the Bastion.

### How Everything Flows

```text
+------------------+     +---------------------+     +----------------------+
|  Prepared USB    | --> |   Bastion Server    | --> |  Bare-Metal Targets  |
|  (Offline Kit)   |     |  edge.example.internal    |  (Power On via PXE)  |
+------------------+     |  192.0.2.10         |     +----------+-----------+
                         |  - DHCP / DNS / HTTP|                |
                         |  - Local Registry   |                | Automatic hardware
                         |  - Collector (:5000)| <--------------+ report (CPU, RAM,
                         |  - Web UI   (:3003) |                  disks, NICs, serial)
                         +----------+----------+
                                    |
                                    v
                         +---------------------+     +----------------------+
                         |  Operator Browser   | --> |  OpenShift Cluster   |
                         |  Assign roles,      |     |  (Installed Offline  |
                         |  review & launch    |     |   on Bare Metal)     |
                         +---------------------+     +----------------------+
```

```mermaid
flowchart LR
    A[Prepared USB Drive] -->|Automated Install| B[Bastion Host<br/>edge.example.internal<br/>192.0.2.10]
    B -->|Network Boot / PXE| C[Bare-Metal Servers<br/>Power On]
    C -->|Auto Hardware Report<br/>Port 5000| B
    B -->|Open in Browser<br/>HTTPS Port 3003| D[Web UI<br/>Assign Roles & Review]
    D -->|Launch Offline Install| E[Running OpenShift<br/>Bare-Metal Cluster]
```

> **Note on example addresses in this guide:** Every IP address (`192.0.2.x`) and hostname (`edge.example.internal`) in this handbook is a safe documentation placeholder. Substitute the actual Bastion IP and hostname provided on your site sheet.

---

## Before You Start (Physical Checklist)

Take two minutes to verify the physical setup before plugging anything in.

### What You Need on Site

- [ ] **Prepared Bastion USB Drive** — The bootable offline installation drive prepared for your site.
- [ ] **Bastion Host** — One server or workstation that will act as your offline control box (minimum recommended: 4+ CPU cores, 16+ GB RAM, and enough disk space for the offline container images).
- [ ] **Target Bare-Metal Servers** — The physical servers that will become your OpenShift cluster (for example, 3 control-plane nodes, or 3 control-plane + worker nodes).
- [ ] **Local Network Switch & Ethernet Cables** — Connecting the Bastion, the target servers' network ports, and your operator laptop on the same isolated (air-gapped) network.
- [ ] **Power & Console Access** — Power cables connected; monitor + keyboard plugged into the Bastion (or remote console access via the server's built-in management port, such as Dell iDRAC or HPE iLO).
- [ ] **BIOS / UEFI Network Boot Enabled on Target Servers** — On each target server, ensure **Network Boot / PXE Boot** (UEFI IPv4 PXE or Legacy PXE matching your site plan) is enabled on the port plugged into the provisioning switch.
- [ ] **Operator Laptop** — Any laptop with a modern web browser (Chrome, Edge, or Firefox) plugged into the local network.
- [ ] **Site Handoff Sheet** — Your site's Bastion hostname (e.g., `edge.example.internal`), Bastion IP (e.g., `192.0.2.10`), and the Bastion admin password (`<your-password>`).

### What You Do NOT Need

- **No Internet Connection** — Everything runs 100% offline. Do not plug the isolated provisioning network into the public internet.
- **No Git or Source Code** — You will never clone a repository, merge a branch, or edit code.
- **No Linux Administration Experience** — Everyday work happens in the browser. On the rare occasion you run a console check, you only copy and paste a single safe command from this handbook.
- **No Manual MAC Address Typing** — Target servers introduce themselves to the Web UI automatically.

---

## Step 1: Boot & Install the Bastion

This step turns your blank Bastion machine into a fully loaded offline installer box.

### Checklist

1. **Plug in the USB drive** into the Bastion server and connect its Ethernet cable to your local provisioning switch.
2. **Power on the Bastion** and open its one-time boot menu (commonly `F11`, `F12`, or `F8` during startup, depending on the hardware vendor).
3. **Select the USB drive** as the boot device and press **Enter**.
4. **Let the automated installer run.** The screen will scroll through Linux installation messages and copy the offline software packages onto the Bastion's internal drive. You do **not** need to answer prompts.
5. **Wait for the first reboot.** Once the base operating system finishes installing, the Bastion will reboot automatically.
   - *Tip:* Unplug the USB drive as soon as the machine begins rebooting (or make sure the internal disk is first in the boot order) so it doesn't boot the USB installer a second time.
6. **Wait for First-Boot Configuration (`edge-configure`).** On its very first boot from the internal disk, the Bastion automatically runs a one-time setup script that:
   - Configures local offline package repositories and the web server (port `8080`).
   - Starts the **Web UI** (`ocp-metal-ui` on HTTPS port `3003`) and its local PostgreSQL database.
   - Starts the **Hardware Collector** (`hw-interrogator` on port `5000`) and publishes the discovery boot image.
   - Sets up local DNS, DHCP, and the offline container registry (Quay).
   - Securely shreds the temporary bootstrap password file once setup finishes cleanly.

### How Do You Know Step 1 Is Finished?

You are done with Step 1 when:
- The Bastion's screen switches to the **normal graphical login prompt** (or console login prompt), **AND**
- The completion marker file `/var/lib/edge-configure.done` exists on the Bastion.

> **Calm Note:** First-boot setup takes several minutes while container images load into local storage. Give it patience—do not power-cycle the Bastion while text is still scrolling or disk activity lights are blinking steadily. If anything failed during first boot, the Bastion keeps its retry state and automatically tries again on the next reboot.

---

## Step 2: Check That Everything Is Green

Before powering on your target servers, confirm that the Bastion's Web UI and background services are healthy.

### 2A. Open the Web UI from Your Laptop

1. Plug your laptop into the same local network as the Bastion.
2. Open a web browser and go to:
   ```text
   https://edge.example.internal:3003
   ```
   *(If local DNS isn't set on your laptop yet, use the Bastion's IP address instead, e.g., `https://192.0.2.10:3003`.)*
3. **Accept the Local Security Certificate Warning.**  
   Because this box runs completely offline with no public internet certificate authority, your browser will show a warning like *"Your connection is not private"* or *"Warning: Potential Security Risk Ahead."*
   - **This is completely normal and expected on an air-gapped network.**
   - Click **Advanced** → **Proceed to edge.example.internal (unsafe)** (Chrome/Edge) or **Accept the Risk and Continue** (Firefox).
4. Confirm that the **OpenShift Bare-Metal Builder** dashboard loads cleanly.

### 2B. Optional: Check System Health in Cockpit (Browser)

If you want a friendly browser view of the Bastion's CPU, memory, disks, and services without touching a command line, open:
```text
https://edge.example.internal:9090
```
Accept the local certificate warning and log in with the Bastion admin account (for example, `ocpadmin`) and `<your-password>`.

### 2C. Optional: Run the One-Command Health Check (Console)

If you are sitting at the Bastion's console (or connected over SSH) and want a quick, read-only "all-green" report across all 5 pipeline stages (bastion services, PXE/iPXE boot files, hardware reports, Web UI, and install runner), run:

```sh
ANSIBLE_CONFIG=/var/lib/edge-ansible/ansible.cfg \
ansible-playbook -c local -i /var/lib/edge-ansible/hosts.yml \
  /var/lib/edge-ansible/playbooks/pipeline_status.yml
```

You can also verify the two core web services directly with two quick read-only checks:

```sh
# 1. Check the Web UI health endpoint (should return HTTP 200 / ok)
curl --fail --cacert /var/lib/ocp-metal-ui/tls/tls.crt \
  https://127.0.0.1:3003/api/v1/health

# 2. Check the Hardware Collector health endpoint (should return HTTP 200 / ok)
curl --fail http://127.0.0.1:5000/healthz
```

When both return cleanly and the Web UI loads in your browser, **everything is green—move to Step 3!**

---

## Step 3: Discover Your Bare-Metal Servers

Now let your physical servers introduce themselves automatically.

> **Working iLO/iDRAC or not, both paths work.** Servers normally discover themselves by network boot (PXE), which needs no iLO at all. If a server has a working iLO/iDRAC, you can also discover it through Redfish (Option A below) or Redfish virtual media (Option B below). If the iLO/iDRAC is missing, locked, or broken, leave the BMC fields blank and use PXE/iPXE or a USB stick: see [No Working iLO / iDRAC?](#no-working-ilo--idrac-manual--pxe-only-path).

### Checklist

1. **Confirm cabling:** Make sure each target bare-metal server has its provisioning network port plugged into the same switch/VLAN as the Bastion.
2. **Power on your target servers** (one at a time or all together).
3. **Ensure they network-boot (PXE):**
   - If a server is brand-new or has PXE first in its boot order, it will automatically ask the Bastion for an IP address and download the lightweight **Discovery Image** (a stateless RAM-only inspection image that does **not** wipe or touch any hard drives yet).
   - If a server tries to boot an older OS from its internal disk, press the hardware one-time boot key (e.g., `F11` / `F12`) and choose **IPv4 Network / PXE Boot**.
4. **Watch the Web UI:**
   - Open `https://edge.example.internal:3003` and go to the **Discovered Nodes** page.
   - The page refreshes automatically every **15 seconds**.
   - Within 2–5 minutes of powering on, each server will appear automatically with its **serial number**, CPU count, memory size, detected disks, and network interfaces (MAC addresses).
   - **You do not need to type any MAC addresses by hand.**

### Alternative Discovery Methods (If PXE Is Unavailable on a Server)

If a particular server cannot PXE boot on your network, you have two built-in fallbacks. Both use the server's iLO/iDRAC and are **optional**; with no working iLO, see [No Working iLO / iDRAC?](#no-working-ilo--idrac-manual--pxe-only-path).

- **Option A — Built-In BMC / Redfish Pull (Right in the Web UI):**  
  In the Web UI, open **BMC Profiles**, enter the server's out-of-band management HTTPS address (Dell iDRAC, HPE iLO, Supermicro, or other Redfish BMC, e.g., `https://192.0.2.51`), and click retrieve. The UI pulls the server's hardware inventory directly over HTTPS and adds it to the same list. *(BMC credentials are used in transit only and are never written to disk.)*
- **Option B — Virtual Media Discovery ISO:**  
  Mount the Bastion's ready-made discovery ISO through the server's iLO/iDRAC Virtual Media console using this URL:
  ```text
  http://edge.example.internal:8080/pub/discovery/hw-discovery.iso
  ```
  Boot from Virtual CD/DVD, and the server will send the exact same automatic hardware report to the Web UI.

---

## Step 4: Configure & Launch the OpenShift Install

Once all of your target servers appear on the **Discovered Nodes** page, you are ready to assign roles and build the cluster.

> **Two ways to boot the servers for install. Both work.**
> - **Working iLO/iDRAC:** fill in each node's BMC address and credentials, and the Bastion boots the servers for you through Redfish virtual media.
> - **No working iLO/iDRAC:** leave the BMC fields blank. When the install starts, boot each server yourself from the network (PXE/iPXE) or from a USB stick written from `agent.x86_64.iso`. Step-by-step: [No Working iLO / iDRAC?](#no-working-ilo--idrac-manual--pxe-only-path).

### Checklist

1. **Review the Cluster Blueprint:**
   - In the Web UI, open the **Cluster Blueprint** page.
   - Verify the cluster name, base domain (e.g., `example.internal`), network settings (API IP, Ingress IP, DNS, and subnet—such as `192.0.2.0/24`), and save.
2. **Assign Each Server to a Role / Inventory Name:**
   - Go to **Discovered Nodes** (or **Inventory Config**).
   - Link each discovered server (matched automatically by its hardware **serial number**) to its cluster node name and role (for example, `control-0`, `control-1`, `control-2`, and any `worker-*` nodes).
   - For each node, use the dropdowns to choose:
     - **Install Disk** (the OS drive where OpenShift will install—shown with size, model, and serial so you don't pick the wrong drive).
     - **Network Interface (NIC)** (the active port connected to your cluster network).
   - Save your configuration.
3. **Review and Generate Configuration Files:**
   - Open the **Review and Confirm** page.
   - Double-check every server's name, serial number, disk, and network card. Click **Refresh** if a server just reported in.
   - Click **Generate Ansible Files**.
   - *Important:* Clicking **Generate Ansible Files** safely writes the reviewed inventory, host variables, and OpenShift config files into the Bastion's workspace—**it does not erase disks or start the install yet**, so you can double-check everything with zero stress.
4. **Launch the OpenShift Installation:**
   - Once you are happy with the reviewed configuration, trigger the install step from the Web UI's install controls (handled safely on the Bastion by the built-in `ocp-install-runner` service, which verifies file checksums and runs one install at a time).
   - The Bastion prepares the OpenShift boot images, reboots or boots the target servers into Red Hat Enterprise Linux CoreOS, and bootstraps the cluster completely offline using the local Quay container registry.
5. **Watch Progress Calmly:**
   - Monitor job progress and live redacted logs directly from the Web UI.
   - A full bare-metal OpenShift installation typically takes **35–60 minutes** depending on server speed and disk type. Servers will reboot once or twice during installation—this is normal.
   - When the install completes, the Web UI reports **Succeeded**, and your OpenShift cluster is ready for use!

---

## No Working iLO / iDRAC? (Manual / PXE-Only Path)

> **Good news: you do NOT need working iLO, iDRAC, or Redfish BMCs to discover hardware or install OpenShift.**  
> Out-of-band management (BMC) is a convenience, never a requirement. If a server's iLO/iDRAC is dead, unlicensed, unplugged, or has an unknown password, use the steps below. Everything else in this handbook stays the same.

### Discovery Without iLO
1. Power on each server by hand (the physical power button, or the PDU outlet).
2. As it starts, press the BIOS/UEFI one-time boot key (usually `F12`, `F11`, or `F9` depending on the vendor).
3. Choose **IPv4 Network / PXE Boot** on the port cabled to the Bastion's switch. The server boots the discovery image and reports itself to the Web UI exactly as in [Step 3](#step-3-discover-your-bare-metal-servers).
4. Missing BMC/IPMI details are safely ignored: the server simply shows **"Not reported"** for its BMC, and you can still assign roles, pick disks and NICs, and click **Generate Ansible Files**.
5. If PXE is blocked on that server too, write the discovery ISO (`http://edge.example.internal:8080/pub/discovery/hw-discovery.iso`) to a USB stick (see Option B below for how) and boot from USB instead.

### Install Without iLO — Option A: Network Boot (PXE/iPXE)
- On a Bastion build that supports it (build-the-builder), set `ocp_cluster_agent_iso_pxe_enabled: true`. The Bastion then runs `openshift-install agent create pxe-files` and serves the OpenShift Agent-based installer's kernel, initrd, and rootfs over iPXE.
- When the Web UI says the install is waiting for nodes to boot, power on each node and PXE-boot it (same one-time boot key as above). The nodes pick up the installer and the install continues on its own.

### Install Without iLO — Option B: USB Stick
1. Get the installer image `agent.x86_64.iso`:
   - copy it off the Bastion (for example with WinSCP, or `scp admin@192.0.2.10:<path-shown-in-the-install-log>/agent.x86_64.iso .`), **or**
   - when the Bastion has `ocp_cluster_agent_iso_publish_enabled: true`, download it in your browser from the Bastion HTTP URL printed in the install log (on `http://edge.example.internal:8080/`).
2. Write it to a USB drive (8 GB or larger; **this erases the stick**):
   - Windows: **Rufus** (choose "DD image" mode if asked) or **Fedora Media Writer**.
   - macOS / Linux: **Fedora Media Writer**, or `sudo dd if=agent.x86_64.iso of=/dev/sdX bs=4M status=progress conv=fsync` (replace `/dev/sdX` with the USB device; double-check it).
3. Plug the stick into each node, power on, press the one-time boot key, and choose the USB device. Make one stick per node or move it from node to node once each has booted the installer.
4. Watch progress in the Web UI as usual. When nodes reboot to install to disk, remove the USB stick if the server keeps booting from it.

---

## Key URLs & Ports Reference

| Service | Example URL / Address | Port | What It's For |
| --- | --- | --- | --- |
| **OpenShift Bare-Metal Web UI** | `https://edge.example.internal:3003` | `3003` (HTTPS) | Your main operator screen: view discovered servers, assign disks/NICs, review, and launch installs. |
| **Cockpit System Console** | `https://edge.example.internal:9090` | `9090` (HTTPS) | Optional browser view of Bastion CPU, memory, disks, and system services. |
| **Hardware Collector** | `http://edge.example.internal:5000/healthz` | `5000` (HTTP) | Background service that receives hardware reports from booting servers and forwards them to the Web UI. |
| **Local HTTP / Discovery ISO** | `http://edge.example.internal:8080/pub/discovery/hw-discovery.iso` | `8080` (HTTP) | Serves offline software repositories and the virtual-media discovery ISO. |
| **SSH Console Access** | `ssh ocpadmin@192.0.2.10` | `22` (TCP) | Optional command-line access to the Bastion for health checks or troubleshooting. |

---

## Glossary in Plain English

You don't need to memorize these terms—use this table whenever you hear an acronym on site.

| Term | Plain-English Meaning |
| --- | --- |
| **Air-Gap** | A network that is physically disconnected from the public internet for security or remote-site reliability. Every file needed for installation lives locally on the Bastion. |
| **Bastion** | The single "helper" server you boot from the USB drive. It hosts the Web UI, local software packages, container images, and network boot services so your cluster servers can install offline. |
| **Bare-Metal** | Physical servers sitting in a rack (no virtualization layer like VMware underneath). OpenShift installs directly onto the physical hardware. |
| **PXE / iPXE** | *"Pixie"* — Network booting. Instead of booting from a USB stick or hard drive, a server asks the local network for a tiny boot program from the Bastion and starts up over Ethernet. |
| **Discovery Image (IPA)** | A small, read-only Linux image (based on Ironic Python Agent) that runs entirely in a server's memory (RAM) for a few minutes to inspect hardware and report back to the Web UI. It does not modify hard drives. |
| **BMC (iDRAC / iLO / Redfish)** | The tiny built-in "remote control computer" inside every enterprise server (Dell calls it **iDRAC**, HPE calls it **iLO**, and **Redfish** is the modern standard language they speak). Lets you power-cycle servers, view the screen, or mount virtual ISOs remotely. |
| **OpenShift** | Red Hat's enterprise Kubernetes platform—the software that runs and manages containerized applications across your cluster of servers. |
| **Pull Secret** | A digital license/authentication file that allows OpenShift to download container images. In an air-gapped setup, it authenticates against your Bastion's local registry instead of the public internet. |
| **SSH Key** | A pair of cryptographic keys (like a lock and key) used for passwordless, secure administrative access to cluster nodes if emergency troubleshooting is ever needed. |
| **Quay / Local Registry** | The offline "app store" running on your Bastion that holds all the pre-loaded OpenShift container images so servers don't need internet access. |
| **Ignition** | The automated first-boot recipe OpenShift gives each server to format its OS disk, configure its network card, and join the cluster without anyone sitting at the keyboard. |
| **Self-Signed Certificate** | A local encryption certificate created by the Bastion itself. Because it wasn't issued by an internet authority, browsers show a one-time warning before letting you proceed. |

---

## "If You See X, Do Y" Recovery Cards

Stay calm—almost every issue on an air-gapped site has a fast, safe fix.

### Card 1: Browser says *"Your connection is not private"* or *"Security Risk"*
- **Why it happens:** The Bastion generates its own local HTTPS certificate so traffic stays encrypted offline. Public browsers don't recognize local offline certificates automatically.
- **What to do:**
  1. Confirm the address bar shows your real Bastion hostname or IP (`https://edge.example.internal:3003` or `https://192.0.2.10:3003`).
  2. Click **Advanced** → **Proceed** (Chrome/Edge) or **Accept the Risk and Continue** (Firefox).
  3. You only need to click through once per browser session.

---

### Card 2: Target server does NOT PXE boot (boots old OS or says *"No bootable device"*)
- **Why it happens:** Network boot (PXE) is disabled in BIOS/UEFI, the cable is plugged into the wrong network port, or another port is ahead in the boot order.
- **What to do:**
  1. Reboot the server and press the one-time boot menu key (`F11` or `F12`).
  2. Choose **IPv4 Network / PXE Boot** on the port connected to the Bastion's switch.
  3. Check the Ethernet port link lights on both the server and the switch.
  4. If PXE is blocked on that server, use **Step 3 — Option A (BMC/Redfish)** or **Option B (Virtual Media ISO at `http://edge.example.internal:8080/pub/discovery/hw-discovery.iso`)**. No working iLO? Write that ISO to a USB stick instead: see [No Working iLO / iDRAC?](#no-working-ilo--idrac-manual--pxe-only-path).

---

### Card 3: Target server boots the Discovery Image, but never shows up in the Web UI
- **Why it happens:** The server couldn't reach port `5000` on the Bastion, the Hardware Collector service stopped, or the Web UI hasn't refreshed yet.
- **What to do:**
  1. Wait **30 seconds** (the Web UI auto-refreshes every 15 seconds) and click **Refresh** in the UI.
  2. On the Bastion console, check that the collector is healthy:
     ```sh
     curl --fail http://127.0.0.1:5000/healthz
     ```
  3. If it does not respond, restart the collector:
     ```sh
     sudo systemctl restart hw-interrogator.service
     ```
  4. Confirm the target server and Bastion are on the same network/VLAN and no firewall is sitting between them blocking port `5000` or `8080`.

---

### Card 4: Server appears with the wrong network card (NIC) or wrong VLAN
- **Why it happens:** Multi-port servers often have 4–8 Ethernet ports; the cable may be plugged into a different port than planned, or the switch port is on the wrong VLAN.
- **What to do:**
  1. In the Web UI, click the discovered server and look at its **Interfaces** list—only plugged-in ports show an active link/IP.
  2. Select the active interface you want OpenShift to use in the **NIC dropdown**, **OR** move the patch cable to the intended switch port and reboot the server into discovery again (a fresh report updates the hardware list automatically while keeping your saved preferences).
  3. Ask your network team to verify the switch port's VLAN tag matches the Bastion's provisioning/cluster VLAN.

---

### Card 5: Bastion first-boot setup didn't finish (no login screen or `/var/lib/edge-configure.done` missing)
- **Why it happens:** First-boot setup hit a temporary hiccup (such as a loose network cable or slow storage) and safely paused so it can retry.
- **What to do:**
  1. Reboot the Bastion once—if `/var/lib/edge-configure.done` is absent, `edge-configure.service` automatically retries on the next boot.
  2. If it still does not finish, log in on the console as `root` (or via `sudo`) and check the service status:
     ```sh
     systemctl status edge-configure.service
     ```
  3. To re-run setup and save a full log file for support:
     ```sh
     /root/configure.sh > /root/configure-rerun.log 2>&1
     echo $?
     ```
     An exit code of `0` means setup succeeded.

---

### Card 6: Web UI (`:3003`) or Hardware Collector (`:5000`) stops responding
- **Why it happens:** A container needed a restart after a power flicker or maintenance event. Your saved inventory and preferences are safely stored in PostgreSQL on disk.
- **What to do:**
  1. On the Bastion console (or via SSH), restart the service cleanly:
     ```sh
     sudo systemctl restart ocp-metal-ui.service
     sudo systemctl restart hw-interrogator.service
     ```
  2. Wait 10 seconds and re-check both health URLs:
     ```sh
     curl --fail --cacert /var/lib/ocp-metal-ui/tls/tls.crt https://127.0.0.1:3003/api/v1/health
     curl --fail http://127.0.0.1:5000/healthz
     ```
  3. Reload `https://edge.example.internal:3003` in your browser.

---

### Card 7: Forgot the Bastion admin password or locked out of console
- **Why it happens:** The site handoff sheet isn't nearby or the wrong password was typed.
- **What to do:**
  1. Check the **Site Handoff Sheet** provided with your prepared USB drive for the admin username (e.g., `ocpadmin`) and `<your-password>`.
  2. Remember: you do **not** need the Bastion Linux password to use the Web UI at `https://edge.example.internal:3003`—only for Cockpit (`:9090`) or SSH/console access.
  3. If you genuinely lost the Linux console password and need console access, contact your site lead or rebuild the Bastion from the prepared USB drive (see Card 10).

---

### Card 8: Discovery shows an *"HTTP 409 / Already Enrolled"* message
- **Why it happens:** That server's hardware ID was already recorded by the collector during an earlier discovery run, and the collector is protecting the existing record from accidental overwrite.
- **What to do:**
  1. Check the **Discovered Nodes** page in the Web UI—the server is likely already listed there and ready to use!
  2. If you intentionally swapped hardware or want a clean re-discovery of that node, delete the old node entry in the Web UI (or clear its old JSON report on the Bastion under `/var/lib/hardware-inventory/`) and reboot the server into discovery.

---

### Card 9: Server shows up without a serial number (or cannot be linked)
- **Why it happens:** The Web UI uses a server's hardware serial number to reliably link physical hardware to its cluster role. Some white-box or lab servers leave the SMBIOS serial number blank.
- **What to do:**
  1. Check the server's BIOS/UEFI **System Information** screen to confirm a valid serial number is set.
  2. Alternatively, use the **BMC / Redfish** retrieval option in the Web UI, or create a **Named Placeholder Host** on the Inventory page before linking.

---

### Card 10: You want to start completely fresh
- **Why it happens:** You are moving the kit to a new lab, testing a second cluster, or want a clean slate.
- **What to do:**
  - **To reset only the discovered nodes:** Delete unwanted nodes directly in the Web UI (`Discovered Nodes` page) and re-boot the servers you want to discover.
  - **To rebuild the entire Bastion from scratch:** Plug the prepared USB drive back into the Bastion, boot from USB, and repeat **Step 1**. Everything installs cleanly from the offline drive in one automated pass.

---

*End of Operator & Field Handbook. Keep the companion 1-Page Quick-Reference Cheat Sheet taped inside the rack door or beside your laptop.*
