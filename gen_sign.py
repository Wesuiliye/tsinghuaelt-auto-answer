import hashlib
import uuid


def generate_sign(server_time: str, user_id: int = 1305567, school_id: int = 3,
                  course_id: str = "10000", page_id: str = "5f3f1c4126ab672e5835eabb",
                  version: str = "3.0.149"):
    client_time = str(uuid.uuid4())
    request_id = str(uuid.uuid4())

    # 原始URL参数 (不含sign)
    base_params = f"courseId={course_id}&pageId={page_id}&userId={user_id}"
    extra_params = f"clientTime={client_time}&diResU={user_id}&diLoohcs={school_id}&version={version}&request_id={request_id}"
    query_string = f"{base_params}&{extra_params}"

    # 提取所有参数名，排序拼接
    param_keys = "".join(sorted([p.split("=")[0] for p in query_string.split("&")]))

    # 计算sign: MD5(serverTime + clientTime + paramKeys + userId)
    raw = f"{server_time}{client_time}{param_keys}{user_id}"
    sign = hashlib.md5(raw.encode()).hexdigest()

    print(f"clientTime: {client_time}")
    print(f"request_id: {request_id}")
    print(f"paramKeys:  {param_keys}")
    print(f"sign:       {sign}")
    print()
    print(f"完整URL:")
    print(f"/tsenglish/exercise/record_for_detail?{query_string}")
    print()
    print(f"Header:")
    print(f"sign: {sign}")

    return client_time, sign


if __name__ == "__main__":
    # ========== 在这里填入你的 serverTime ==========
    server_time = input("请输入 serverTime: ").strip()
    if not server_time:
        print("错误: serverTime 不能为空")
    else:
        generate_sign(server_time)
