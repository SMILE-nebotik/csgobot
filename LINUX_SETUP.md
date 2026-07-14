# CS2 Bot - Налаштування для Linux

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
- Працювати без прив'язки до вікна
