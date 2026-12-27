# Installing Plone-in-a-box on an up-to-date Ubuntu box with a Fully-Qualified-Domain-Name.
## Introduction
The most recent test was on a Raspberry Pi 4B with a clean Ubuntu 26 installed on a 64 GB sd-card. This should work on cards down to 32 GB and even less. The system will be faster if an SSD is used instead. This was also tested on a Pi 4B running a customized system with lots of other stuff but  no web services on it, with no ill effects. This would, however, clobber existing web server installations.

The actual hardware type should not matter. The tests were to illustrate how minimal they need to be.

This only works if the server has a fully-qualified-domain-name (FQDN) and the http and https ports (80 and 443) are open.

## Prerequisites
* Update the server to at least Ubuntu version 24.04 LTS or preferably 26.04 or greater. Ideal is a new install.
* Make sure it has a working version of `curl`. You can get it with:
```bash
sudo apt install curl
```
* make sure it has a working version of the `SSH` tools. You can get it with:
```bash
sudo apt install ssh
```
* You must have a verifiable e-mail address to get a free LetsEncrypt security certificate, which is necessary if you want to use https (recommended).
* Set up your network so that the server has a fully-qualified-domain-name. Either a dynamic DNS name from an organization such as [noip.com](https://noip.com) or a registered domain name (from [CloudFlare](https://www.cloudflare.com/), [GoDaddy](https://www.godaddy.com/), etc...) that points to the IP address of your server.

The test case used dynamic DNS from a free account provided by [noip.com](https://noip.com) setup on the router for a small home network. The DMZ (pinhole for http and https) was pointed at the server LAN IP. Many router GUIs have options for this. For the few of you setting this up using a custom router the iptables entries to create such a pinhole are:
```
#HTTPS/HTTP pinhole in firewall. The DMZ.
-A PREROUTING -p tcp -m tcp -i WANInterfaceName --dport 443 -j DNAT --to-destination Webserver.Internal.IP
-A POSTROUTING -o LANInterfaceName -p tcp -d Webserver.Internal.IP --dport 443 -j SNAT --to-source Router.Internal.IP
-A PREROUTING -p tcp -m tcp -i WANInterfaceName --dport 80 -j DNAT --to-destination Webserver.Internal.IP
-A POSTROUTING -o LANInterfaceName -p tcp -d Webserver.Internal.IP --dport 80 -j SNAT --to-source Webserver.Internal.IP

# WANInterfaceName is WAN and LANInterfaceName is LAN
-A POSTROUTING -o WANInterfaceName -j MASQUERADE

# HTTP/HTTPS  from LAN
-A INPUT -i LANInterfaceName -p tcp --dport 80 -j ACCEPT
-A INPUT -i LANInterfaceName -p tcp --dport 443 -j ACCEPT

#HTTPS from WAN
-A INPUT -i WANInterfaceName -p tcp --dport 443 -m conntrack --ctstate NEW,ESTABLISHED -j ACCEPT

#Allow traffic to be forwarded from the HTTPS/HTTP pinhole
-A FORWARD -i WANInterfaceName -o LANInterfaceName -p tcp --syn --dport 443 -m conntrack --ctstate NEW -j ACCEPT
-A FORWARD -p tcp -m tcp -i WANInterfaceName -o LANInterfaceName -d Webserver.Internal.IP -m conntrack --ctstate NEW,RELATED,ESTABLISHED --dport 443 -j ACCEPT
-A FORWARD -p tcp -m tcp -i WANInterfaceName -o LANInterfaceName -d Webserver.Internal.IP -m conntrack --ctstate NEW,RELATED,ESTABLISHED --dport 80 -j ACCEPT
```
## Installation
1. Download the latest release from [collective.plone-in-a-box](https://github.com/collective/plone-in-a-box/releases/latest). Choose your favorite archive type. Instructions assume `.tar.gz`. For version 2.28 the command line to download was:
```bash
wget https://github.com/collective/plone-in-a-box/archive/refs/tags/2.28.tar.gz
```
2. Within the directory to which it was downloaded decompress:
```bash
tar -xf 2.28.tar.gz
```
3. Navigate to the `src` directory within the decompressed release:
```bash
cd plone-in-a-box-2.28/src
```
4. Edit `user-data.sh` with appropriate values:
```bash
nano user-data.sh
```
At minimum you must provide values for the empty strings in the following `export` statements. The string values you supply must be between the single quotation marks. The file has additional information about each in the comments:

* `export ADMIN_PASSWORD=''` set only if you have a good password and a safe place to store it. Otherwise, it is probably best to use the automatic password generation.
* `export DOMAIN=''` which specifies the FQDN of your site.
* `export LETSENCRYPT_EMAIL=''` needs to be set to a valid e-mail.
* `export SITE_TIMEZONE='UTC'` should be set to your timezone preference.

There are other choices that can be left at the defaults or set if you wish. If the site is going to have external users you will eventually have to set up the e-mail SMTP services, but that can be done later.

5. If you actually use `nano` type `ctrl x` to exit and answer yes to the question about save changes/buffer. You have to hit `<return>` when the file name is shown to completely exit.
6. Make the file executable:
```bash
chmod u=rwx user-data.sh
```
7. Run the script and wait.
```bash
sudo ./user-data.sh
```
Now wait. This can take 30+ minutes on something low powered like a Rasberry Pi. If you point a computer browser on a different computer at the FQDN you will get a web page showing the update status once the web server (nginx) is installed. Initially, it will be an http connection. If you set up the router to your network as the device that gets the FQDN, then you will need to point directly at the LAN IP of the server or access the FQDN through an external VPN. The last is the best way to see what things look like to the external network.
