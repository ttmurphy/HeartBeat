"""Maa Agent 子进程入口及自定义能力注册。"""

import sys
from pathlib import Path

# 入口通常从 assets/ 目录执行，显式加入仓库根目录以稳定解析 agent 子包。
REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from maa.agent.agent_server import AgentServer

# 导入模块时会执行装饰器注册；别名保留用于明确展示已启用的 Agent 功能。
from agent import my_action, my_reco
from agent.choice import action as choice_action
from agent.cycle import action as cycle_action
from agent.stamina import action as stamina_action
from agent.treasure import action as treasure_action


def main():
    """初始化 Maa 运行环境，并连接宿主传入的 Agent socket。"""

    if len(sys.argv) < 2:
        print("Usage: python main.py <socket_id>")
        print("socket_id is provided by AgentIdentifier.")
        sys.exit(1)
        
    # socket_id 由 Maa Client 的 AgentIdentifier 自动附加到命令行末尾。
    socket_id = sys.argv[-1]

    # AgentServer.join() 会阻塞至宿主断开，随后再安全释放服务端资源。
    AgentServer.start_up(socket_id)
    AgentServer.join()
    AgentServer.shut_down()


if __name__ == "__main__":
    main()
