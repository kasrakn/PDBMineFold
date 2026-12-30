import asyncio
import aiohttp
import random

async def producer(queue:asyncio.Queue, items: list):
    for item in items:
        await queue.put(item)
        
async def fetch_worker(worker_id: int, queue:asyncio.Queue, session: aiohttp.ClientSession):
    while True:
        url, data = await queue.get()
        try:            
            # Do the processes on that item
            async with session.post(url, data=data) as response:
                response.raise_for_status()
                data = await response.json()
                
                # TODO: Extract the KDE plots with a separate process
                loop = asyncio.get_event_loop()
                kde_plot = await loop.run_in_executor(
                    executor,
                    extract_kde,
                    data
                )
    
                # TODO: Store the retrieved data on a different thread on disk
                io_response = await asyncio.to_thread(
                    store_kde, kde_plot
                )
                
        except(aiohttp.ClientError, asyncio.TimeoutError) as e:
            print(f"Worker {worker_id} failed: {url}: {e}")
            
        finally:
            await queue.task_done
            
        
RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}    

async def new_fetch(worker_id: int, queue: asyncio.Queue, session: aiohttp.ClientSession, max_attempts: int=5):
    while True:
        url, data = await queue.get()
        
        for attempt in range(max_attempts):
            try:
                async with session.post(url=url, data=data) as response:
                    response.raise_for_status()
                    return await response.json()
            except aiohttp.ClientResponseError as e:
                if e.status not in RETRYABLE_STATUS:
                    raise("Failed to send the request. " + e)
                
                if attempt == max_attempts - 1:
                    raise(f"Reached the maximum number of attemps on {url}")
            except (
                aiohttp.ClientConnectionError,
                aiohttp.ClientPayloadError,
                aiohttp.ClientTimeout
            ):
                if attempt == max_attempts - 1:
                    raise(f"Reached the maximum number of attemps on {url}")
            
            # Exponential backoff with full jitter
            backoff = min(30, 2 ** attempt)
            delay = random(0, backoff)
            await asyncio.sleep(delay)

async def main():
    """ if using concurrency
    ## Get the number of cores used from the cli args
    # from concurrent.futures import ProcessPoolExecutor
    # with ProcessPoolExecutor(max_workers=4) as executor:
    #     # Create asynchronous workers
    #     # Pass executor to the workers
    """

    num_workers = 20  # TODO: get from the cli args
    client_timeout = 120  # 2 minutes TODO get from cli args
    
    queue = asyncio.Queue(maxsize=100)
    timeout = aiohttp.ClientTimeout(total=client_timeout)
    connector = aiohttp.TCPConnector(limit=num_workers)
    
    async with aiohttp.ClientSession(timeout, connector) as session:
        workers = [
            asyncio.create_task(fetch_worker(i, queue, session))
            for i in range(num_workers)
        ]
    
        # define tasks
        urls = []  # TODO: list of urls
        
        # Feed the queue
        await producer(queue, urls)
        
        # TODO: add sentinal terminal signals
        
        # Wait until all the items in the queue have been processed
        await queue.join()
        
        # Stop the workers
        for task in workers:
            await task.cancel()
            
        # Wait for worker cancelation
        await asyncio.gather(*workers, return_exceptions=True)
        
        print("All tasks completed")
    
if __name__ == "__main__":
    asyncio.run(main())
    
        

  
        