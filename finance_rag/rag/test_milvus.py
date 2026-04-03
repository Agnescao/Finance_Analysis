from pymilvus import MilvusClient
if __name__ == "__main__":
    c = MilvusClient(uri="tcp://120.26.48.71:19530", user="root", password="Milvus")
    print(c.list_collections())