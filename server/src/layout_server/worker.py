"""独立任务进程；监督管道关闭时退出，避免服务退出留下无人管理的求解器。"""

import os
import sys
import threading

from layout_core.cli import main


def watch_supervisor():
    try:
        while os.read(sys.stdin.fileno(),1):
            pass
    finally:
        os._exit(3)


if __name__=="__main__":
    threading.Thread(target=watch_supervisor,daemon=True).start()
    main()
