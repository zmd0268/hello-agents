from colorama import Fore
from camel.societies import RolePlaying
from camel.utils import print_text_animated
from camel.models import ModelFactory
from camel.models.openai_compatible_model import OpenAICompatibleModel
from camel.types import ModelPlatformType
from dotenv import load_dotenv
from openai.types.chat import ChatCompletion, ChatCompletionMessage
from openai.types.chat.chat_completion import Choice
import os
import time

load_dotenv()


# --- 修复 ClinePass 网关非流式响应被 {"data": {...}} 包裹导致 choices=None ---
# camel 的 ChatAgent 同步路径要求非流式 ChatCompletion，但 ClinePass 的非流式
# 返回会把结果包一层 data，OpenAI SDK 解析出 choices=None。
# 这里给 OpenAICompatibleModel 的同步请求打补丁：底层强制用流式请求，
# 再把流式分片聚合成一个标准的 ChatCompletion 对象返回给 camel。
def _patched_request_chat_completion(self, messages, tools=None):
    request_config = self._prepare_request_config(tools)
    request_config["stream"] = True
    request_config["stream_options"] = {"include_usage": True}

    stream = self._client.chat.completions.create(
        messages=messages,
        model=self.model_type,
        **request_config,
    )

    uid = model = created = None
    role = "assistant"
    content_parts = []
    finish_reason = None
    usage = None

    for chunk in stream:
        if chunk.id:
            uid = chunk.id
        if chunk.model:
            model = chunk.model
        if chunk.created:
            created = chunk.created
        if chunk.usage:
            usage = chunk.usage
        if chunk.choices:
            choice = chunk.choices[0]
            if choice.delta:
                if choice.delta.role:
                    role = choice.delta.role
                if choice.delta.content:
                    content_parts.append(choice.delta.content)
            if choice.finish_reason:
                finish_reason = choice.finish_reason

    message = ChatCompletionMessage(
        role=role,
        content="".join(content_parts) or None,
    )
    return ChatCompletion(
        id=uid or "chatcmpl-stream",
        choices=[Choice(index=0, message=message, finish_reason=finish_reason)],
        created=created or int(time.time()),
        model=model or self.model_type,
        object="chat.completion",
        usage=usage,
    )


OpenAICompatibleModel._request_chat_completion = _patched_request_chat_completion

LLM_API_KEY = os.getenv("LLM_API_KEY")
LLM_BASE_URL = os.getenv("LLM_BASE_URL")
LLM_MODEL = os.getenv("LLM_MODEL_ID")

#创建模型,在这里以Qwen为例,调用的百炼大模型平台API
model = ModelFactory.create(
    model_platform=ModelPlatformType.QWEN,
    model_type=LLM_MODEL,
    url=LLM_BASE_URL,
    api_key=LLM_API_KEY
)

# 定义协作任务
task_prompt = """
创作一本关于"拖延症心理学"的短篇电子书，目标读者是对心理学感兴趣的普通大众。
要求：
1. 内容科学严谨，基于实证研究
2. 语言通俗易懂，避免过多专业术语
3. 包含实用的改善建议和案例分析
4. 篇幅控制在8000-10000字
5. 结构清晰，包含引言、核心章节和总结
"""

print(Fore.YELLOW + f"协作任务:\n{task_prompt}\n")

# 初始化角色扮演会话
role_play_session = RolePlaying(
    assistant_role_name="心理学家", 
    user_role_name="作家", 
    task_prompt=task_prompt,
    model=model
)

print(Fore.CYAN + f"具体任务描述:\n{role_play_session.task_prompt}\n")

# 开始协作对话
chat_turn_limit, n = 30, 0
input_msg = role_play_session.init_chat()

while n < chat_turn_limit:
    n += 1
    assistant_response, user_response = role_play_session.step(input_msg)
    
    print_text_animated(Fore.BLUE + f"作家:\n\n{user_response.msg.content}\n")
    print_text_animated(Fore.GREEN + f"心理学家:\n\n{assistant_response.msg.content}\n")
    
    # 检查任务完成标志
    if "CAMEL_TASK_DONE" in user_response.msg.content:
        print(Fore.MAGENTA + "✅ 电子书创作完成！")
        break
    
    input_msg = assistant_response.msg

print(Fore.YELLOW + f"总共进行了 {n} 轮协作对话")