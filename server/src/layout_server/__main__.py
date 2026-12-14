"""独立服务入口；默认仅监听本机，客户端通过同一 HTTP 合同连接。"""

import argparse
import os
from pathlib import Path
import secrets
import socket

import uvicorn

from .app import create_app
from .storage import atomic_json, read_json


def main():
    project_root=Path(__file__).resolve().parents[3]
    parser=argparse.ArgumentParser(description="ZXD 排房 C/S 服务")
    parser.add_argument("--host",default="127.0.0.1")
    parser.add_argument("--port",type=int,default=0)
    parser.add_argument("--root",type=Path,default=project_root/"server/var/data")
    parser.add_argument("--connection-file",type=Path,default=project_root/"server/var/connection.json")
    parser.add_argument("--examples-root",type=Path,
                        default=project_root.parent/"doc/独立排房引擎验证/20261023")
    parser.add_argument("--origin",action="append",default=[])
    args=parser.parse_args()
    connection=args.connection_file.resolve()
    previous=read_json(connection) if connection.is_file() else {}
    token=previous.get("token") or secrets.token_urlsafe(32)
    if len(token)<32:
        token=secrets.token_urlsafe(32)
    sock=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
    sock.bind((args.host,args.port))
    sock.listen(128)
    port=sock.getsockname()[1]
    url="http://"+("127.0.0.1" if args.host=="0.0.0.0" else args.host)+":"+str(port)
    app=create_app(args.root,token,args.examples_root,args.origin)
    atomic_json(connection,dict(url=url,token=token,pid=os.getpid(),version="0.2.0"))
    connection.chmod(0o600)
    print("ZXD 排房服务："+url,flush=True)
    model=app.state.models.snapshot()
    print("C/S 图纸、任务、对话与 DXF 导出接口已启用",flush=True)
    print("模型配置："+(model["model"] if model["configured"] else "尚未配置"),flush=True)
    server=uvicorn.Server(uvicorn.Config(app,host=args.host,port=port,log_level="warning"))
    try:
        server.run(sockets=[sock])
    finally:
        sock.close()


if __name__=="__main__":
    main()
