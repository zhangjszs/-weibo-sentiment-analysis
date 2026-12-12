
"""Repeatable sentiment hot-path benchmark. Usage: python bench_sentiment.py [N]"""
import json
import logging
import statistics
import sys
import time

sys.path.insert(0, "src")
logging.disable(logging.CRITICAL)

def bench(fn, repeats=5, warmup=1):
    times=[]
    for i in range(repeats+warmup):
        t0=time.perf_counter()
        fn()
        dt=(time.perf_counter()-t0)*1000
        if i >= warmup:
            times.append(dt)
    return statistics.median(times), min(times), max(times)

def main():
    N = int(sys.argv[1]) if len(sys.argv)>1 else 200
    from services.sentiment_service import SentimentService
    from services.sentiment_service.strategies import (
        CustomModelStrategy,
        SnowNLPStrategy,
    )
    results = {}

    texts = [f"用户{i}：" + ("这个产品真的很不错，推荐大家购买！物流很快，值得购买" if i%3==0 else ("质量一般，价格有点贵，物流也慢" if i%3==1 else "客服态度很好，包装精美，性价比不错")) for i in range(N)]

    st = SnowNLPStrategy()
    st.analyze(texts[0])
    med,lo,hi=bench(lambda: [st.analyze(t) for t in texts])
    results["snownlp_strategy_batch"]=med

    SentimentService.analyze_batch(texts[:1], mode="simple")
    med,lo,hi=bench(lambda: SentimentService.analyze_batch(texts, mode="simple"))
    results["api_batch_simple"]=med

    med,lo,hi=bench(lambda: SentimentService.analyze_distribution(texts, mode="simple", sample_size=N))
    results["api_distribution_simple"]=med

    ctexts = [f"用户{i}：这个产品真的很不错，推荐大家购买！唯一编号{i}" for i in range(N)]
    cm = CustomModelStrategy()
    cm.analyze(ctexts[0])
    # fresh instance to bypass memory cache: same backend, no cache hits
    import services.sentiment_service.cache as C
    def custom_uncached():
        C._stats.memory_cache.clear()
        cm2 = CustomModelStrategy()
        cm2.analyze_batch(ctexts)
    med,lo,hi=bench(custom_uncached, repeats=3)
    results["api_batch_custom_uncached"]=med

    print(json.dumps({k:(round(v,1)) for k,v in results.items()}, indent=1))

if __name__=="__main__":
    main()
