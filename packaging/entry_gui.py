"""打包入口：双击 exe 默认进桌面端；显式传 --cli / --tk 时尊重用户选择。"""
import sys

import main


def _main():
    args = sys.argv[1:]
    if not any(a in ('--gui', '--tk', '--cli') for a in args):
        args = ['--gui'] + args
    sys.argv = [sys.argv[0]] + args
    main.main()


if __name__ == '__main__':
    _main()
