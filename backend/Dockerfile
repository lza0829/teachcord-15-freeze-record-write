FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
COPY app ./app
ENV 数据目录=/data
ENV 预置目录=/fixtures
ENV 冻证验收目录=/data/冻证验收
EXPOSE 12910
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "12910"]
