#!/usr/bin/env python3

import time

from b2sdk.v1 import *
from loguru import logger


class Timer:
    def __init__(self, name=""):
        self.name = name

    def __enter__(self):
        # Note: don't use time.clock() or time.process_time()
        #       because those don't record time during sleep calls
        #       but we need to record sleeps for when we're waiting
        #       for async network replies
        self.start = time.perf_counter()

    def __exit__(self, *args):
        self.end = time.perf_counter()
        self.interval = self.end - self.start
        if self.name:
            logger.info(f"[{self.name}] Duration: {self.interval}")
        else:
            logger.info("Duration: {}", self.interval)


info = InMemoryAccountInfo()
b2_api = B2Api(info)
application_key_id = "0003..."
application_key = "K000X..."
bucket_name = "..."
b2_file_name = "..."  # no leading slash for full path name
local_file_name = "save.out"

with Timer("Authorize..."):
    b2_api.authorize_account("production", application_key_id, application_key)

with Timer("Bucket by name..."):
    bucket = b2_api.get_bucket_by_name(bucket_name)

for x in range(1):
    with Timer(f"Fetch {x}..."):
        # download_dest = DownloadDestLocalFile(f"{local_file_name}{x}")
        # B2 SDK clearly isn't downloading the file after the first time
        download_dest = DownloadDestBytes()
        bucket.download_file_by_name(b2_file_name, download_dest)
