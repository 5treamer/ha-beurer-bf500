# Beurer BF 500 Installer

Installs the **Beurer BF 500** integration to `/config/custom_components/beurer_bf500` and then
exits. This add-on is only an installer; the integration itself reads the scale.

## Install
1. Settings → Add-ons → Add-on store → ⋮ → **Repositories** → add this repository.
2. Install and **start** "Beurer BF 500 Installer".
3. The log says "installed". Then **restart Home Assistant**.
4. Set up the integration: see the repository README.

## Updates
When Home Assistant offers an update of the add-on, there is a new version of the integration:
1. Install the update.
2. **Start** the add-on (it copies the new version).
3. **Restart Home Assistant.**

The add-on also starts briefly at every boot of the Pi and checks the integration. If it is up to
date, it does nothing.

## Permissions
- Write access to the Home Assistant configuration folder. It changes nothing there but
  `custom_components/beurer_bf500` and leaves everything else untouched.
- No network, no Home Assistant API, no access to other folders.

## First pairing
After setting up the integration, the scale must be paired once: step on it, stay on it until it
shows a six-digit code, and press SET on the scale within 30 seconds when Home Assistant shows
the same code. Details and the problems we ran into are in the repository README.

## Uninstall
Removing the add-on leaves the integration in place. To remove it: first delete the integration
under Devices & services, then delete the folder `custom_components/beurer_bf500` and restart
Home Assistant.
