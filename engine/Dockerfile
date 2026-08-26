FROM public.ecr.aws/lambda/python:3.14

COPY vendor/pydip /tmp/pydip
RUN pip install --no-cache-dir --target "${LAMBDA_TASK_ROOT}" /tmp/pydip

COPY __init__.py adjudicator.py map_render.py "${LAMBDA_TASK_ROOT}/engine/"

CMD ["engine.adjudicator.lambda_handler"]