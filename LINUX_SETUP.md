# CS2 Bot - Налаштування для Linux

## Швидкий старт на новій машині

`pip install -r requirements.txt` покриває тільки Python-пакети. Окремо
потрібно ще декілька речей - без них або взагалі не запуститься, або
запуститься "сліпим"/без керування.

### 1. Системні пакети (не pip)

```bash
# Arch/Manjaro:
sudo pacman -S xdotool steam
# опційно:
sudo pacman -S firejail   # пісочниця для CS2 (розділ 10 нижче) - без неї бот
                           # просто не пропонує пісочницю, не падає
sudo pacman -S grim slurp # запасний варіант захоплення екрана на Wayland -
                           # основний шлях (xwayland_window) працює й без них
```

`xdotool` обов'язковий - без нього бот не знайде вікно CS2 і не отримає
хоткеї. Решта - опційні, з graceful fallback (`check_linux.py` про це скаже).

### 2. Права на /dev/uinput (миша/клавіатура/хоткеї без root)

```bash
sudo usermod -aG input $USER
# ПОТІМ ПЕРЕЛОГІНИТИСЯ (вийти з сесії і зайти знову) - membership групи
# не підхоплюється в уже відкритій сесії
```

Без цього кроку бот або впаде при спробі створити віртуальну мишу/клавіатуру
(`controls/mouse/uinput_mouse.py`), або (якщо запущений через `sudo`) буде
працювати, але тоді на Wayland-сесії ламається GUI - `sudo` губить
`WAYLAND_DISPLAY`/`XAUTHORITY`, і Qt не може підключитись до дисплея. Бот
більше НЕ вимагає root - завжди запускати як звичайний користувач:
`./venv/bin/python gui.py`.

### 3. AI-моделі - НЕ в git

`.gitignore` навмисно ріже `*.pt`/`*.engine`/`*.onnx` (важкі бінарники).
Свіжий клон репозиторію не має жодної моделі - `vision/yolov8/` треба
наповнити окремо (скопіювати з іншої машини, з бекапу, або перенавчити).
Без цього кроку бот впаде на старті з "No usable detector model".

**`.engine`-файли (TensorRT) прив'язані до конкретної версії TensorRT і
часто до конкретної архітектури GPU** - файл, збудований на одній машині,
може просто не завантажитись на іншій. Якщо переносиш на іншу відеокарту:
або перенеси `.pt` і переекспортуй `.engine` на місці
(`tools/export_tensorrt.py`), або лиши тільки `.pt` - `auto` (за замовчуванням
у `DetectorConfig.weights_path`) сам підбере найкращий з того, що реально
завантажується (`vision/models.py`).

### 4. GSI (дані про матч з CS2)

Бот сам копіює `gsi/gamestate_integration_cs2bot.cfg` у теку CS2 при
першому старті (`main.py::_sync_gsi_cfg`). CS2 читає GSI-конфіги ТІЛЬКИ при
старті - якщо гра вже була запущена, її треба перезапустити один раз після
першого запуску бота, інакше `gsi_pos`/`gsi_map` не працюватимуть (бот
працюватиме, просто на резервному, менш точному джерелі позиції).

### 5. Перевірка і запуск

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python check_linux.py     # покаже, чого саме не вистачає
./venv/bin/python gui.py  # НЕ sudo
```

Акаунти (`accounts.db`) і статистика (`stats.json`) локальні й гітігноряться
- на новій машині список акаунтів буде порожній, додаються заново через GUI
(вкладка «Акаунти»).

## Проблеми портування з Windows на Linux

### 1. **Windows-специфічні залежності (НЕ працюють на Linux)**
- `pywin32` - Windows API (win32gui, win32api, win32con)
- `pydirectinput` - Windows DirectInput
- `dxcam` - Windows DirectX захоплення екрану

### 2. **Модулі що використовують Windows API**

#### Захоплення вікон:
- `utils/win32.py` - використовує `win32gui.FindWindow()` для пошуку CS2 вікна
- `grabbers/win32_grabber.py` - захоплення через Windows GDI
- `grabbers/dxcam_grabber.py` - DirectX capture (тільки Windows)
- `grabbers/d3dshot_grabber.py` - Direct3D capture (тільки Windows)

#### Керування мишею:
- `controls/mouse/win32_mouse.py` - win32api для руху миші
- `controls/mouse/pydirectinput_mouse.py` - DirectInput (тільки Windows)

#### Що ПРАЦЮЄ на Linux:
- `controls/mouse/pynput_mouse.py` ✅ (кросплатформенний)
- `controls/mouse/pyautogui_mouse.py` ✅ (кросплатформенний)
- `grabbers/mss_grabber.py` ✅ (кросплатформенний)
- `grabbers/obs_vc_grabber.py` ✅ (працює через OpenCV)

### 3. **Що потрібно для запуску на Linux**

#### Залежності для Linux:
```bash
# Створити venv
python -m venv venv
source venv/bin/activate

# Базові залежності (без Windows пакетів)
pip install numpy opencv-python torch keyboard ultralytics mss pynput pyautogui

# Для роботи keyboard на Linux треба root або налаштувати udev правила
```

#### Зміни в коді:
1. **Видалити Windows-специфічні імпорти** або зробити їх опціональними
2. **Змінити `utils/win32.py`** - замінити на Linux альтернативу (xdotool, wmctrl)
3. **Налаштувати `config.py`** - використовувати:
   - Grabber: `mss` або `obs_vc`
   - Mouse: `pynput` або `pyautogui`
4. **Пошук вікна CS2** - на Linux використати `xdotool` або задати область вручну

### 4. **CS2 на Linux**
CS2 працює через Proton/Wine, тому:
- Вікно може мати інший title
- Потрібно знайти вікно через `xdotool search --name "Counter-Strike"`
- Або задати область захоплення екрану вручну в config

### 5. **План адаптації**

1. Створити Linux-версію `utils/win32.py` → `utils/linux.py`
2. Додати fallback у `main.py` для вибору правильного грабера
3. Прибрати Windows-специфічні залежності з requirements
4. Налаштувати keyboard permissions (може потрібен sudo)
5. Протестувати з MSS grabber + pynput mouse

### 6. **Швидкий старт (те що треба зробити ЗАРАЗ)**

```bash
# 1. Встановити залежності без Windows пакетів
cd ~/work/csgobot
source venv/bin/activate
pip install numpy opencv-python torch keyboard ultralytics mss pynput pyautogui

# 2. Встановити системні залежності для keyboard
sudo pacman -S python-evdev  # для keyboard на Linux

# 3. Створити модифікований config.py з Linux налаштуваннями
# 4. Адаптувати utils/win32.py для Linux (xdotool або ручна область)
# 5. Запустити з правами root або налаштувати udev для keyboard
```

### 7. **Альтернативний підхід**
Якщо CS2 не запускається або складно з вікном:
- Задати фіксовану область екрану в конфігу
- Використовувати MSS для захоплення всього екрану

## 8. VM для окремого запуску (Debian + Plasma, QEMU/KVM)

Легка VM (Debian netinst + `plasma-desktop`, сесія X11) для розробки/тесту
проекту окремо від хостової системи. `virt-install` замість `virt-manager` -
GUI-менеджер тягне `spice-gtk`/`gtk-vnc`, які на цій машині конфліктували
через неспівпадіння версій gstreamer-пакетів (`gst-libav` і т.д. лишились
на старій версії) - `qemu-base`+`virt-install` цього уникають.

`qemu:///session` (НЕ `qemu:///system`) - без sudo щоразу, QEMU працює під
твоїм власним юзером, тому ISO/диск у `~/vms/` читаються без проблем
(system-режим піднімає QEMU під окремим `libvirt-qemu`, якому закритий вхід
у `$HOME`). `--network user` замість системної NAT-мережі `default` - для
session-режиму простіше й без окремого мережевого демона.

`--graphics sdl` НЕ ПРАЦЮЄ на цій машині (пакет `qemu-ui-sdl` збирається, але
qemu не бачить модуль - `-display help` показує тільки "none"). Робочий
варіант - `vnc` (вбудований у qemu, не залежить від модулів) + `tigervnc`
як клієнт для перегляду/встановлення.

```bash
# 1. Пакети: headless qemu + libvirt + CLI virt-install + UEFI-прошивка +
#    tigervnc як клієнт для екрану VM (НЕ virt-manager/qemu-desktop - конфлікт
#    з gstreamer; НЕ qemu-ui-sdl - модуль на цій машині зламаний)
sudo pacman -S --needed qemu-base libvirt virt-install edk2-ovmf dnsmasq tigervnc

# 2. Увімкнути libvirtd (потрібен навіть для qemu:///session)
sudo systemctl enable --now libvirtd

# 3. ISO (перевірити свіжу версію на https://www.debian.org/CD/netinst/)
mkdir -p ~/vms/debian-plasma && cd ~/vms/debian-plasma
curl -LO https://cdimage.debian.org/debian-cd/current/amd64/iso-cd/debian-13.6.0-amd64-netinst.iso
curl -sL https://cdimage.debian.org/debian-cd/current/amd64/iso-cd/SHA256SUMS | grep " debian-13.6.0-amd64-netinst.iso$" | sha256sum -c -

# 4. Створити й запустити VM (40GB диск, 4 vCPU, 4GB RAM - підправити під себе)
virt-install \
  --connect qemu:///session \
  --name debian-plasma \
  --memory 4096 --vcpus 4 \
  --disk path=$HOME/vms/debian-plasma/disk.qcow2,size=40 \
  --cdrom $HOME/vms/debian-plasma/debian-13.6.0-amd64-netinst.iso \
  --os-variant debian12 \
  --graphics vnc,listen=127.0.0.1 \
  --network user \
  --noautoconsole

# 5. Підключитись до екрану встановлювача (порт зазвичай :0 = 5900,
#    перевірити командою нижче)
virsh --connect qemu:///session vncdisplay debian-plasma   # напр. 127.0.0.1:0
vncviewer 127.0.0.1:0

# В інсталяторі: обрати тільки "KDE Plasma" (зняти GNOME/інше), на
# екрані вибору дисплей-менеджера/сесії лишити Plasma (X11), НЕ Wayland -
# боту потрібен справжній X11 для XTEST (керування мишею/клавіатурою).

```

VM вже налаштована постійно (RAM 12GB, спільна папка steam-shared через
virtiofs на `~/.local/share/Steam/steamapps`) - нижче не треба повторювати
крок 4, VM вже існує, просто вмикати/вимикати.

## 9. Щоденне користування VM (шпаргалка)

```bash
# Чи щось взагалі запущено
virsh --connect qemu:///session list --all

# Увімкнути
virsh --connect qemu:///session start debian-plasma

# Підключитись до екрану (порт зазвичай :0 - перевірити командою поруч)
virsh --connect qemu:///session vncdisplay debian-plasma
vncviewer 127.0.0.1:0

# Вимкнути (акуратно, як натиснути кнопку живлення - гість сам завершує роботу)
virsh --connect qemu:///session shutdown debian-plasma

# Вимкнути примусово (якщо зависла) - як висмикнути шнур, тільки коли інше не допомогло
virsh --connect qemu:///session destroy debian-plasma
```

На екрані логіну (нижній лівий кут) завжди перевіряти, що обрана сесія
**Plasma (X11)**, не Wayland - інакше боту нема чим керувати мишею/
клавіатурою всередині VM.

Якщо після `start` в VNC довго нічого немає (не встиг GRUB чи інше) -
зняти скріншот поточного кадру без підключення VNC:
```bash
virsh --connect qemu:///session screenshot debian-plasma /tmp/vm.png
```

**GPU passthrough (пізніше, після довчання AI-моделі):** зараз на ноуті
активна тільки NVIDIA dGPU (`lspci` не бачить iGPU - вимкнена в BIOS).
План: увімкнути Intel iGPU в BIOS, хост пересяде на неї, а RTX 4070
Max-Q повністю віддати цій VM через VFIO (`vfio-pci`) - тоді бот
всередині VM зможе юзати CUDA/TensorRT і сама гра матиме 3D-прискорення.
Це окремий, суттєво складніший крок (потрібен IOMMU, unbind nvidia/bind
vfio-pci, XML `<hostdev>` в домені) - робити тільки коли iGPU реально
увімкнена, інакше хост лишиться без відео.
- Працювати без прив'язки до вікна

## 10. CS2 у пісочниці (firejail, лише X11)

Легша альтернатива VM з розділів 8-9: не окрема машина, а сам CS2 (через
Steam-клієнт) запускається в `firejail` прямо на хості. Захищає хост від
багів у грі/боті (файлова система/процеси), не від anti-cheat - Steam
Linux Runtime (pressure-vessel), який CS2 і так уже використовує, лишається
активним усередині цієї пісочниці, просто отримує додатковий шар ізоляції.

```bash
sudo pacman -S firejail
```

Профіль окремо писати не треба - системний `/etc/firejail/steam.profile`
(ставиться разом з пакетом) вже покриває GPU/audio/контролери й whitelist'ить
`~/.local/share/Steam` цілком (де і встановлена CS2, і GSI cfg-шлях з
`config.py::cs2_install_dir`).

Steam тримає single-instance lock - якщо звичайний (не запісочений) клієнт
вже запущений, `sandbox/launcher.py::launch_cs2` сам його коректно гасить
(`steam -shutdown`, дочекатись виходу) і піднімає новий усередині firejail
перед тим, як слати `steam://rungameid/730`.

Вмикається чекбоксом у GUI ("Запускати CS2 в пісочниці") або напряму
`AppConfig.sandbox_enabled=True` в `config.py` - працює лише на профілі
`linux_x11` (Hyprland/Windows не займаються). Вимкнено за замовчуванням;
`python check_linux.py` попереджає, якщо увімкнено, а firejail не
встановлено (бот у такому разі просто запускає CS2 без пісочниці, не падає).
