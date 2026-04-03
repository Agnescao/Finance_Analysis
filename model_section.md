
##### 1. agent chat model
   gpt-4.1-mini,api-key = sk-BhqVpIBKdsCHrpVnOOGDqN63Mmv6yveETPE2w4LuKSKOOp2c,https://xiaoai.plus//v1/chat/completions


#### 2.  Embedding settings (use online provider )
 
    "model": "text-embedding-v3",
              "api_key": "sk-aa5b7a55c36d40cfabb7b3df874c4cb9",
              "openai_base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
              "embedding_dims": 1024,
#### 3. pdf parser mineru settings

    mineru_executable: str = "mineru"
    mineru_timeout_sec: int = 120
    mineru_max_retries: int = 2
    mineru_retry_backoff_sec: float = 2.0


