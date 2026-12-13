# pmsched Community

A local project scheduler for small teams and individual planners. Organise activities by WBS, link dependencies, calculate the critical path, compare baselines and view Gantt charts and cost S-curves. Edit in a browser or connect a local MCP client. No account, hosted service or AI client is required.

![Gantt chart with linked tasks in a sample project](docs/gantt.png)

[Download the source ZIP](https://github.com/SecTionXx/pmsched-community/archive/refs/heads/main.zip) · [MIT License](LICENSE)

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
