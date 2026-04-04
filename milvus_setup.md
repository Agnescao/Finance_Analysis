
# 1、阿里云下载官网指定的脚本文件

  Milvus 在 Milvus 资源库中提供了 Docker Compose 配置文件。要使用 Docker Compose 安
装 Milvus，只需运行
wget https://github.com/milvus-io/milvus/releases/download/v2.6.0/milvus-standalone-docker-compose.yml -O docker-compose.yml

# 2、启动、停止 和删除Milvus数据库的docker容器
sudo docker compose up -d
docker restart milvus-standalone
# Stop Milvus
sudo docker compose down



# 3. 安装attu

docker run -d -p 8080:3000 -e MILVUS_URL=172.17.0.1:19530 --name attu zilliz/attu:v2.6
docker start
docker ps | grep attu


# 4、访问 attu

http://120.26.48.71:8080/#/databases/default/finance_reports_v1/data

http://120.26.48.71:8080/#/

![img.png](images/pdf_parser/img.png)
![img.png](images/milvus/img.png)
![img.png](images/milvus/数据.png)
![img.png](images/milvus/数据2.png)
