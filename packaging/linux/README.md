# EDi Connect — Linux

*[На български](#инсталиране-на-linux) · [In English](#linux-install)*

---

## Инсталиране на Linux

### Какво ти трябва
- Linux x86-64 — Ubuntu 20.04 или по-нов, Debian 11+, Fedora 36+, RHEL 9+,
  Raspberry Pi OS 64-bit. (Изисква glibc 2.14 или по-нов.)
- Достъп до `sudo` — само ако избереш варианта с услуга.

### Вариант 1 — просто го пусни (нищо не се инсталира)

```bash
tar -xzf printerp-bridge-*-linux-x64.tar.gz
cd printerp-bridge-*-linux-x64
./printerp-bridge
```

Толкова. Работи, докато терминалът е отворен. Затваряш го — спира. Нищо не
остава в системата.

### Вариант 2 — като услуга (пуска се сама при стартиране на машината)

```bash
sudo ./install.sh
```

Скриптът копира двоичния файл в `/usr/local/bin/`, слага systemd unit в
`/etc/systemd/system/` и **включва автоматично пускане при всяко стартиране**.
Избери този вариант само ако искаш точно това — например на машина, която стои
включена до принтерите.

### След това
Отвори `http://localhost:7770` в браузър **на същата машина**. Агентът слуша
само локално и отказва връзки отвън, така че от друг компютър в мрежата няма да
се отвори — това е нарочно. Ако слайсърът ти е отворен, той сам подава кода за
сдвояване и не преписваш нищо.

### Управление (само при вариант 2)

| Какво | Команда |
|---|---|
| Състояние | `systemctl status printerp-bridge` |
| Живи съобщения | `journalctl -u printerp-bridge -f` |
| Рестарт | `sudo systemctl restart printerp-bridge` |
| Спиране | `sudo systemctl stop printerp-bridge` |
| Изключване на автостарта | `sudo systemctl disable printerp-bridge` |

### Махане

```bash
sudo ./uninstall.sh
```

Настройките ти остават в `~/.printerp-bridge/`. Изтрий и тази папка, ако искаш
да не остане нищо.

### Ако нещо не тръгне
- **Услугата не стартира:** `journalctl -u printerp-bridge -n 50` — там пише защо.
- **Порт 7770 е зает:** `ss -tlnp | grep 7770` — друг екземпляр или чужд процес.
- **Грешки при връзката:** провери дали изходящият TCP 8883 към
  `mqtt.edufacturing.com` не е спрян от защитна стена.
- **Камерата и картата с памет не се виждат:** те минават през HTTPS на порт
  7771. Ако в съобщенията пише, че сертификат не е намерен, значи ползваш билд
  без вграден сертификат — вземи официалния пакет.

---

## Linux Install

### Requirements
- Linux x86-64 — Ubuntu 20.04+, Debian 11+, Fedora 36+, RHEL 9+,
  Raspberry Pi OS 64-bit. (Needs glibc 2.14 or newer.)
- `sudo` access — only for the service option.

### Option 1 — just run it (installs nothing)

```bash
tar -xzf printerp-bridge-*-linux-x64.tar.gz
cd printerp-bridge-*-linux-x64
./printerp-bridge
```

That is all. It runs while the terminal is open; close it and it stops. Nothing
is left behind on the system.

### Option 2 — as a service (starts automatically on boot)

```bash
sudo ./install.sh
```

Copies the binary to `/usr/local/bin/`, installs a systemd unit into
`/etc/systemd/system/`, and **enables start-on-boot**. Pick this only if that is
what you want — for example on a machine that stays on next to the printers.

### Then
Open `http://localhost:7770` in a browser **on the same machine**. The agent
listens on loopback only and refuses requests from elsewhere, so it will not
open from another computer on the LAN — that is deliberate. If your slicer is
open, it hands the pairing code over by itself.

### Operations (service option only)

| Action | Command |
|---|---|
| Status | `systemctl status printerp-bridge` |
| Live logs | `journalctl -u printerp-bridge -f` |
| Restart | `sudo systemctl restart printerp-bridge` |
| Stop | `sudo systemctl stop printerp-bridge` |
| Disable autostart | `sudo systemctl disable printerp-bridge` |

### Uninstall

```bash
sudo ./uninstall.sh
```

Your pairing config stays at `~/.printerp-bridge/`. Delete that folder too for a
clean removal.

### Troubleshooting
- **Service won't start:** `journalctl -u printerp-bridge -n 50` says why.
- **Port 7770 in use:** `ss -tlnp | grep 7770`.
- **Connection errors:** check that outbound TCP 8883 to `mqtt.edufacturing.com`
  is not blocked by a firewall.
- **Camera and SD card missing:** those go over HTTPS on port 7771. If the log
  says no certificate was found, you are running a build without the bundled
  certificate — use the official package.
