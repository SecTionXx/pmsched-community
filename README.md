# pmsched Community

A local project scheduler for small teams and individual planners. Organise activities by WBS, link dependencies, calculate the critical path, compare baselines and view Gantt charts and cost S-curves. Edit in a browser or connect a local MCP client. No account, hosted service or AI client is required.

![Gantt chart with linked tasks in a sample project](docs/gantt.png)

[Download the source ZIP](https://github.com/SecTionXx/pmsched-community/archive/refs/heads/main.zip) · [MIT License](LICENSE)

## Install with an AI assistant / สั่ง AI ติดตั้งให้

Copy **one** prompt into an AI assistant that can run commands **on the computer where you want to use the app**. A chat-only assistant can guide you but cannot install it. Prefer to install it yourself? Skip to [Quick start](#quick-start).

คัดลอกข้อความด้านล่างไปให้ AI ที่ใช้ Terminal บนเครื่องปลายทางได้ ไม่ต้องติดตั้ง Hermes หรือเชื่อมต่อ MCP เพื่อใช้งานเว็บ

### ภาษาไทย — คัดลอกทั้งกล่อง

```text
ติดตั้ง pmsched Community บนเครื่องนี้ให้ฉัน แล้วเปิดหน้าเว็บและตรวจว่าใช้งานได้จริง
ต้นทาง: https://github.com/SecTionXx/pmsched-community

1. ตรวจว่าคุณรันคำสั่งบนเครื่องของฉันได้ ไม่ใช่บนคลาวด์หรือเครื่องชั่วคราวของคุณ
   ถ้าไม่ได้ ให้บอกข้อจำกัดและแนะนำคำสั่งสำหรับเครื่องฉันแทน อย่ารายงานว่าติดตั้งแล้ว
2. ตรวจระบบปฏิบัติการและ Python (แนะนำ 3.12) ถ้าขาดสิ่งจำเป็นให้ถามก่อนติดตั้งเพิ่ม
   ใช้โฟลเดอร์ใหม่ที่ฉันเขียนได้ เช่น ~/pmsched-community ถ้าพบของเดิมให้หยุดถาม
   อย่าเขียนทับโค้ด ฐานข้อมูล หรือไฟล์งานเดิม
3. ใช้ git clone https://github.com/SecTionXx/pmsched-community.git หรือถ้าไม่มี Git
   ให้ดาวน์โหลด ZIP ของ main จาก GitHub แล้วแตกไฟล์ เข้าโฟลเดอร์ที่มี pyproject.toml
4. อ่าน Quick start ใน README เลือกชุดคำสั่งตามระบบ สร้าง .venv ในโฟลเดอร์นี้
   ใช้ Python ใน .venv รัน -m pip install -e . แล้วรัน -m pip check ไม่ใช้ sudo
   ถ้า PMSCHED_COMMUNITY_DB หรือ PMSCHED_COMMUNITY_OUTPUT ชี้ไปที่งานเดิม ให้หยุดถามก่อนเปิดเว็บ
5. ตรวจว่าพอร์ต 8876 ว่าง ถ้าไม่ว่างให้เลือกพอร์ตว่างอื่นโดยไม่หยุดโปรแกรมเดิม
   ใช้ pmsched ใน .venv รัน web --host 127.0.0.1 --port 8876 ใน Terminal แยก
   เปลี่ยนเลขพอร์ตตามที่เลือก เปิดเฉพาะในเครื่อง ไม่เปิดให้เครือข่ายภายนอกเข้าถึง
6. ตรวจว่าโปรเซสยังทำงาน หน้า / ตอบ HTTP 200 และ /api/health ตอบ JSON ที่ ok เป็น true
   ใช้พอร์ตจริง เปิดเว็บในเบราว์เซอร์ถ้าทำได้ ไม่สร้างข้อมูลทดสอบในฐานใช้งานจริง
7. แจ้ง URL ที่เปิดได้ โฟลเดอร์ติดตั้ง ตำแหน่งฐานข้อมูล วิธีหยุด และคำสั่งเปิดครั้งถัดไป
   ถ้าขั้นตอนไหนไม่ผ่าน ให้บอกข้อผิดพลาดและวิธีแก้ ไม่ต้องตั้ง Auto Start หรือ MCP
```

### English — copy the whole prompt

```text
Install pmsched Community on this computer, launch it and verify it works.
Source: https://github.com/SecTionXx/pmsched-community

1. Confirm you can run commands on my computer, not just in a remote sandbox.
   If not, give me local commands instead of claiming installation succeeded.
2. Detect my OS and Python version (prefer 3.12). Ask before installing missing prerequisites.
   Use a new writable folder such as ~/pmsched-community. If it already exists, stop and ask.
   Do not overwrite an existing installation, database or exports.
3. Run git clone https://github.com/SecTionXx/pmsched-community.git or, without Git,
   download and extract the main branch ZIP. Enter the folder containing pyproject.toml.
4. Follow the OS-specific Quick start in README. Create a dedicated .venv, use its Python
   to run -m pip install -e . and then -m pip check. Do not use sudo. If PMSCHED_COMMUNITY_DB
   or PMSCHED_COMMUNITY_OUTPUT points to existing work, ask before starting the server.
5. Check port 8876. If busy, pick another free port without stopping other processes.
   In a separate terminal, use the .venv pmsched executable to run
   web --host 127.0.0.1 --port 8876 with the actual port. Keep it local only.
6. Confirm the process stays up, GET / returns HTTP 200 and GET /api/health returns JSON
   with ok set to true on the selected port. Open the local URL in my browser if possible.
   Do not create sample data in my working database.
7. Report the verified URL, installation and database paths, how to stop the server,
   and the exact restart command. Report any failure and its remedy. Skip autostart and MCP.
```

## Quick start

Download and extract the source or clone the repository. From its top-level folder, use Python 3.12 and a **dedicated environment**. Install Sarabun or Noto Sans Thai on the computer before exporting bilingual PDF reports.

macOS / Linux:
```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/pmsched web
```

Windows PowerShell:
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\pmsched.exe web
```

Open http://127.0.0.1:8876/ if your browser does not open. Stop with Ctrl+C. To restart, run just the last command. For a first plan, create a project with a start date, add a WBS group, then add activities A100 and A200. Enter A100 as the predecessor of A200, select Schedule and open Gantt. Save a baseline before updating progress. PDF exports start as drafts; the author and document number are optional.

## เริ่มใช้งาน

ติดตั้งตามระบบปฏิบัติการด้านบน แล้วเปิดเว็บในเครื่องเพื่อสร้างโครงการใหม่ เพิ่มกลุ่มงานและกิจกรรม ตั้งปฏิทินและวันหยุดเอง ระยะเวลาและเวลารอคิดเป็นวันทำงาน วันที่กรอกใช้ ค.ศ. YYYY-MM-DD รายงาน PDF มีข้อความไทยและใช้วันที่ พ.ศ. ควรติดตั้งฟอนต์ Sarabun ก่อนเปิดโปรแกรมครั้งแรก

## Local data and safety

The editable install uses `data/pmsched.db` and `output/` inside this checkout. Keep the folder writable. Change paths with `PMSCHED_COMMUNITY_DB` and `PMSCHED_COMMUNITY_OUTPUT`. Back up the database with SQLite backup or close all writers before copying the data directory. Back up before importing: replace mode overwrites tasks. Only import trusted files. Never commit project data.

**Single trusted user only.** No login or access controls. Keep the default loopback binding; do not publish the web server. GitHub hosts source, not project data or a live application. Do not point this edition at another installation’s database. Avoid simultaneous edits. Validate exported MS Project XML in your target software before relying on it.

## Optional tools

Use the virtual environment’s `pmsched --help` for command-line operations. For MCP over stdio, configure your trusted client to launch the absolute path to this environment’s Python with the absolute path to `pmsched_mcp.py` as its only argument. This grants access to local scheduling operations including modifications and file exports.

For tests, activate the environment and run `python -m pip install -e ".[dev]"` then `python -m pytest -q`.
