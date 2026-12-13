
from flask import Flask, jsonify, request
from flask_cors import CORS
from werkzeug.exceptions import HTTPException
import psutil
import platform
import time
import subprocess
import os

app = Flask(__name__)

# Configuración CORS
allowed_origins = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS",
        "http://localhost:5173,https://uno2-orpin.vercel.app"
    ).split(",")
    if origin.strip()
]

CORS(app, resources={
    r"/api/*": {
        "origins": allowed_origins,
        "methods": ["GET", "OPTIONS"],
        "allow_headers": ["Content-Type", "Authorization"]
    }
})

BOOT_TIME = psutil.boot_time()


def bytes_to_gb(value):
    return round(value / (1024 ** 3), 2)


def error_response(message, status=500):
    return jsonify({
        "success": False,
        "error": message,
        "timestamp": int(time.time())
    }), status


# Inicializar medición de CPU de procesos
for proc in psutil.process_iter():
    try:
        proc.cpu_percent(interval=None)
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        continue


@app.get("/api/health")
def health():
    return jsonify({
        "success": True,
        "status": "online",
        "message": "Linux Server Monitor API funcionando",
        "timestamp": int(time.time())
    })


@app.get("/api/system")
def system_info():
    memory = psutil.virtual_memory()
    swap = psutil.swap_memory()
    disk = psutil.disk_usage("/")
    cpu_freq = psutil.cpu_freq()

    return jsonify({
        "system": platform.system(),
        "hostname": platform.node(),
        "release": platform.release(),
        "version": platform.version(),
        "architecture": platform.machine(),
        "platform": platform.platform(),
        "python": platform.python_version(),

        "cpu": {
            "usage": psutil.cpu_percent(interval=0.15),
            "cores": psutil.cpu_count(logical=False) or psutil.cpu_count(),
            "logical_cores": psutil.cpu_count(),
            "frequency_mhz": round(cpu_freq.current, 0)
                if cpu_freq else None
        },

        "memory": {
            "total": memory.total,
            "used": memory.used,
            "available": memory.available,
            "percent": memory.percent
        },

        "swap": {
            "total": swap.total,
            "used": swap.used,
            "percent": swap.percent
        },

        "disk": {
            "total": disk.total,
            "used": disk.used,
            "free": disk.free,
            "percent": disk.percent
        },

        "uptime": int(time.time() - BOOT_TIME),
        "boot_time": int(BOOT_TIME)
    })


@app.get("/api/processes")
def processes():
    limit = min(
        max(request.args.get("limit", default=25, type=int), 1),
        100
    )

    sort_by = request.args.get("sort", "cpu")
    allowed_sorts = {"cpu", "memory", "name"}

    if sort_by not in allowed_sorts:
        sort_by = "cpu"

    rows = []

    for proc in psutil.process_iter([
        "pid",
        "name",
        "username",
        "memory_percent",
        "status"
    ]):
        try:
            info = proc.info

            rows.append({
                "pid": info.get("pid"),
                "name": info.get("name") or "Unknown",
                "username": info.get("username") or "—",
                "cpu": round(proc.cpu_percent(interval=None), 2),
                "memory": round(info.get("memory_percent") or 0, 2),
                "status": info.get("status") or "unknown"
            })

        except (
            psutil.NoSuchProcess,
            psutil.AccessDenied,
            psutil.ZombieProcess
        ):
            continue

    rows.sort(
        key=lambda item: (
            item[sort_by].lower()
            if sort_by == "name"
            else item[sort_by]
        ),
        reverse=sort_by != "name"
    )

    return jsonify({
        "total": len(rows),
        "items": rows[:limit]
    })


@app.get("/api/network")
def network_info():
    counters = psutil.net_io_counters()

    if counters is None:
        return error_response(
            "No se pudo obtener información de red.",
            503
        )

    interfaces = {}
    stats = psutil.net_if_stats()

    for name, addresses in psutil.net_if_addrs().items():
        interface_stats = stats.get(name)

        interfaces[name] = {
            "is_up": interface_stats.isup if interface_stats else None,
            "speed_mbps": interface_stats.speed if interface_stats else None,

            "addresses": [
                {
                    "family": str(addr.family),
                    "address": addr.address,
                    "netmask": addr.netmask
                }
                for addr in addresses
            ]
        }

    return jsonify({
        "bytes_sent": counters.bytes_sent,
        "bytes_received": counters.bytes_recv,
        "packets_sent": counters.packets_sent,
        "packets_received": counters.packets_recv,
        "interfaces": interfaces
    })


@app.get("/api/services")
def services():
    if platform.system() != "Linux":
        return jsonify({
            "supported": False,
            "message": "La consulta de servicios systemd requiere Linux.",
            "items": []
        })

    try:
        result = subprocess.run(
            [
                "systemctl",
                "list-units",
                "--type=service",
                "--all",
                "--no-pager",
                "--no-legend"
            ],
            capture_output=True,
            text=True,
            timeout=8,
            check=False
        )

        if result.returncode not in (0, 1) and not result.stdout:
            return jsonify({
                "supported": True,
                "error": result.stderr.strip()
                    or "No se pudieron consultar los servicios.",
                "items": []
            }), 503

        items = []

        for line in result.stdout.splitlines():
            parts = line.split(None, 4)

            if len(parts) >= 4:
                items.append({
                    "name": parts[0],
                    "load": parts[1],
                    "active": parts[2],
                    "sub": parts[3],
                    "description": parts[4] if len(parts) > 4 else ""
                })

        return jsonify({
            "supported": True,
            "items": items
        })

    except FileNotFoundError:
        return jsonify({
            "supported": False,
            "message": "systemctl no está disponible en este entorno.",
            "items": []
        })

    except subprocess.TimeoutExpired:
        return error_response(
            "La consulta de servicios superó el tiempo límite.",
            504
        )


@app.get("/api/disk")
def disk_info():
    disks = []

    for partition in psutil.disk_partitions(all=False):
        try:
            usage = psutil.disk_usage(partition.mountpoint)

            disks.append({
                "device": partition.device,
                "mountpoint": partition.mountpoint,
                "filesystem": partition.fstype,
                "total": usage.total,
                "used": usage.used,
                "free": usage.free,
                "percent": usage.percent
            })

        except (PermissionError, OSError):
            continue

    return jsonify({
        "total": len(disks),
        "items": disks
    })


@app.errorhandler(Exception)
def handle_error(error):
    if isinstance(error, HTTPException):
        return jsonify({
            "success": False,
            "error": error.description
        }), error.code

    app.logger.exception("Error no controlado")

    return jsonify({
        "success": False,
        "error": "Error interno del servidor."
    }), 500


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", "5000")),
        debug=False
    )
    
