import os

# 发布分片即使卡住也定期留下各线程的调用栈，不中断用例或改变退出码。
if os.environ.get("NAIBA_CI_THREAD_DUMP") == "1":
    import faulthandler
    import sys

    faulthandler.dump_traceback_later(60, repeat=True, exit=False, file=sys.stderr)
