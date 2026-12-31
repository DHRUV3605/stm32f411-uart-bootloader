# STM32F411 UART Bootloader

A small custom bootloader for the **STM32F411CEU6 (Black Pill)**. It lives in the first 32 KB of flash and lets you load a new application over **USART1** without an ST-Link. After an update, or when no update is requested, it jumps to the application stored at **0x08008000**.

Built with STM32CubeMX / STM32CubeIDE and the HAL (STM32Cube FW_F4 V1.28.3).

---

## Hardware setup

| Item | Setting |
|------|---------|
| MCU | STM32F411CEU6 (UFQFPN48) |
| Clock | HSI 16 MHz, no PLL (SYSCLK = AHB = APB1 = APB2 = 16 MHz) |
| UART | USART1, **PA9 = TX**, **PA10 = RX**, 115200 baud, 8N1, no flow control |
| Status LED | PC13 (push-pull output, the on-board LED of the Black Pill) |

Connect a USB-to-UART adapter (3.3 V logic):

```
Adapter TX  ->  PA10 (USART1_RX)
Adapter RX  ->  PA9  (USART1_TX)
Adapter GND ->  GND
```

---

## Theory

### 1. Flash memory map

The STM32F411CE has 512 KB of flash split into 8 sectors of different sizes. The bootloader and the application share it like this:

```
0x08000000 +---------------------------+
           |  Sector 0 (16 KB)         |  \
0x08004000 +---------------------------+   >  Bootloader (max 32 KB)
           |  Sector 1 (16 KB)         |  /
0x08008000 +---------------------------+
           |  Sector 2 (16 KB)         |  <- Application starts here
0x0800C000 +---------------------------+     (FLASH_APP_ADDR)
           |  Sector 3 (16 KB)         |
0x08010000 +---------------------------+
           |  Sector 4 (64 KB)         |
0x08020000 +---------------------------+
           |  Sectors 5-7 (128 KB each)|
0x08080000 +---------------------------+
```

The CPU always starts from 0x08000000, so the bootloader runs first on every reset. The application is a normal firmware image that has simply been linked to start at 0x08008000 instead of 0x08000000.

### 2. Boot flow

```
          Reset
            |
   HAL_Init, 16 MHz HSI clock,
   GPIO (PC13) and USART1 init
            |
   Send "BOOT\r\n" on USART1
            |
   Wait up to 5 s for 1 byte
       /             \
  got 'U'        timeout or
     |           any other byte
Firmware_Update()      |
     |                 |
     +-----> go2APP() <+
```

* If the PC sends the byte `'U'` within 5 seconds of `BOOT`, the bootloader starts a firmware update.
* Otherwise it jumps straight to the application already in flash.

### 3. Update protocol (`Firmware_Update()`)

Everything is raw binary, with no framing or replies:

| Step | Direction | Data | What the bootloader does |
|------|-----------|------|--------------------------|
| 1 | MCU -> PC | `BOOT\r\n` | Sent once after reset |
| 2 | PC -> MCU | `'U'` (0x55) | Must arrive within 5 s |
| 3 | PC -> MCU | firmware size, 4 bytes, **little-endian** `uint32` | Received straight into `fw_size` |
| 4 | - | - | Unlock flash, erase **sector 2**, check that 0x08008000 reads `0xFFFFFFFF` (blank) |
| 5 | PC -> MCU | `fw_size` bytes of the `.bin` file | Each byte is received and programmed with `HAL_FLASH_Program(FLASH_TYPEPROGRAM_BYTE, 0x08008000 + i, byte)` |
| 6 | - | - | Check the first word at 0x08008000 is no longer blank, lock flash, jump to the app |

The PC must wait for step 4 to finish before it sends the data, because the bootloader is not reading the UART during that time (see the LED timing below).

### 4. LED progress (PC13)

The LED is toggled after each stage, each followed by a 1 second delay, so you can watch the update move forward:

| Toggle | After |
|--------|-------|
| 1 | Size received |
| 2 | Flash unlocked |
| 3 | Sector 2 erased |
| 4 | Blank check passed |
| 5 | All bytes programmed |
| 6 | First word is no longer blank |
| 7 | Flash locked, about to jump |

If the LED stops changing, the bootloader has either hit `Error_Handler()` (interrupts off, endless loop) or is still waiting for UART bytes.

### 5. Jumping to the application (`go2APP()`)

An ARM Cortex-M vector table starts with two words:

```
APP_ADDR + 0 : initial stack pointer (MSP)
APP_ADDR + 4 : address of Reset_Handler
```

`go2APP()` does this:

1. Reads the first word at 0x08008000 and checks it is a RAM address between `0x20000000` and `0x20020000` (the F411 has 128 KB of SRAM). If not, there is no valid application, the function returns and the bootloader stays in its empty `while (1)` loop.
2. Sets `SCB->VTOR = 0x08008000`, so interrupts use the application's vector table.
3. Loads the application's stack pointer with `__set_MSP()`.
4. Reads the reset handler address from 0x08008004 and calls it. From here the application runs as if it had started from reset.

---

## Building the bootloader

Only `Core/Src/main.c` and the CubeMX file `usart_bootloader.ioc` are in this repo. To get a full CubeIDE project:

1. Open `usart_bootloader.ioc` in STM32CubeIDE (or CubeMX).
2. Click **Generate Code**. CubeMX creates `main.h`, the HAL drivers, the startup file and the linker script.
3. Keep `Core/Src/main.c` from this repo (the bootloader logic is inside the `USER CODE` blocks), build and flash it with an ST-Link once.

The bootloader must stay under 32 KB so it does not reach sector 2. The default linker script does not check this, so look at the build size after each change.

---

## Building an application for this bootloader

Any normal CubeIDE project works after two changes.

### 1. Move the flash origin in the linker script

In the application's `STM32F411CEUX_FLASH.ld`:

```ld
MEMORY
{
  RAM    (xrw) : ORIGIN = 0x20000000, LENGTH = 128K
  FLASH  (rx)  : ORIGIN = 0x08008000, LENGTH = 480K
}
```

With the bootloader as it is now, only sector 2 is erased, so keep the application **at or under 16 KB** (see Known limitations).

### 2. Point the vector table at 0x08008000

In the application's `Core/Src/system_stm32f4xx.c`, enable the user vector table and set the offset:

```c
#define USER_VECT_TAB_ADDRESS
...
#define VECT_TAB_OFFSET         0x00008000U
```

The bootloader already sets `SCB->VTOR` before jumping, but setting it in the application too means it stays correct even if `SystemInit()` runs again.

### 3. Make a `.bin` file

In CubeIDE: **Project > Properties > C/C++ Build > Settings > MCU Post build outputs > Convert to binary file (-O binary)**.

Or from the command line:

```bash
arm-none-eabi-objcopy -O binary app.elf app.bin
```

---

## Sending new firmware

`tools/send_firmware.py` follows the protocol above. **It has not been tested on hardware yet.**

```bash
pip install pyserial
python tools/send_firmware.py COM5 app.bin          # Windows
python tools/send_firmware.py /dev/ttyUSB0 app.bin  # Linux
```

It waits for `BOOT` (press RESET on the board when asked), sends `'U'`, sends the size, waits about 6 s for the erase, then sends the file in small chunks. Options: `--erase-wait`, `--chunk`, `--chunk-delay`, `--baud`.

By hand with a terminal that can send hex (for example RealTerm or Docklight): reset the board, send `55` as soon as `BOOT` appears, send the 4 size bytes little-endian (a 5,000-byte file is `88 13 00 00`), wait about 1 s after the LED has changed 4 times, then send the `.bin` file.

---

## Known limitations

These come from reading the code as it is now:

* **Only 16 KB is erased.** `NbSectors = 1` erases sector 2 only. If the application is bigger than 16 KB, the bytes above 0x0800C000 go into sectors that still hold old data, and flash bits can only be cleared, not set, without an erase, so the written code can come out wrong.
* **No size check.** `fw_size` is used as received. A wrong or huge value is not rejected.
* **No checksum and no replies.** There is no CRC and no ACK/NACK. "Verify" only checks that the first word at 0x08008000 is no longer `0xFFFFFFFF`, not that the whole image arrived correctly.
* **Erase starts with no timeout.** After `'U'`, the bootloader waits forever (`HAL_MAX_DELAY`) for the size and for every data byte. If the PC stops halfway, the board waits until reset, with the application area already erased.
* **The 1 s LED delays slow the update.** There are about 4 seconds of delays between receiving the size and reading the first data byte, and 3 more after programming. Bytes sent during the first wait are lost, so the sender has to pause.
* **No flow control.** Data is read one byte at a time by polling, and each byte is written to flash before the next is read. If bytes get lost at 115200, send smaller chunks with short pauses.
* **Nothing is shut down before the jump.** `go2APP()` does not disable interrupts, stop SysTick or de-initialise USART1 and the clocks. It works here because only the SysTick interrupt is on, but if interrupt-driven peripherals are added to the bootloader they should be disabled before jumping.
* **No way back into the update without a reset.** The update window is only the 5 s after reset. If there is no valid application, the bootloader just sits in its `while (1)` loop.
* **Regenerating code in CubeMX.** The `go2APP()` prototype and `#include <string.h>` sit outside the `USER CODE` blocks, so CubeMX removes them when code is regenerated. Move them into `USER CODE BEGIN PFP` and `USER CODE BEGIN Includes` before regenerating.

---

## Repository layout

```
.
├── Core/
│   └── Src/
│       └── main.c            # bootloader logic (Firmware_Update, go2APP)
├── tools/
│   └── send_firmware.py      # PC-side sender (untested)
├── usart_bootloader.ioc      # STM32CubeMX configuration
└── README.md
```
