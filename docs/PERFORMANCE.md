# Performance Optimization Guide

## Caching Strategy

### 1. Market Data Caching

Market data is cached for 5 seconds to reduce API calls:

```python
# In config.yaml
performance:
  market_data_cache_seconds: 5
```

### 2. Agent Response Caching

Agent decisions are cached for 5 minutes for similar signals:

```python
# In agent.py
cache_ttl_seconds: 300  # 5 minutes
```

### 3. RAG Context Caching

RAG context is cached to reduce embedding costs:

```python
# Context builder caches recent context
```

## Database Optimization

### 1. Batch Writes

Buffer database writes and flush periodically:

```python
# Batch market data writes every 5 seconds
```

### 2. Indexes

Ensure database indexes are created:

```sql
CREATE INDEX idx_market_data_symbol_time ON market_data(symbol, timestamp);
CREATE INDEX idx_trades_timestamp ON trades(timestamp);
```

### 3. Connection Pooling

Reuse database connections:

```python
# DBManager uses connection pooling
```

## Latency Optimization

### 1. Async Operations

All I/O operations are async:

```python
# Market data fetching
# Order placement
# LLM calls
```

### 2. Parallel Processing

Process multiple symbols in parallel:

```python
# Strategy generates signals for all symbols concurrently
```

### 3. Timeout Management

Set appropriate timeouts:

```python
# Market data: 5s
# LLM calls: 10s
# Order placement: 30s
```

## Cost Optimization

### 1. LLM Rate Limiting

Limit LLM calls to 20 per minute:

```python
max_calls_per_minute: 20
```

### 2. Response Caching

Cache similar signals to reduce API costs:

```python
# 5-minute cache reduces costs by ~50%
```

### 3. Context Compression

Compress context to reduce token usage:

```python
# Limit context to top 3 most relevant items
```

## Monitoring Performance

### Key Metrics

1. **Latency**:
   - Risk checks: <10ms
   - LLM calls: <10s
   - Order placement: <1s

2. **Throughput**:
   - Signals per minute
   - Trades per day
   - Agent decisions per hour

3. **Costs**:
   - LLM API costs
   - Database operations
   - Network bandwidth

### Performance Dashboard

Monitor performance in dashboard:
- Response times
- Cache hit rates
- API call counts
- Error rates

## Optimization Tips

1. **Reduce LLM Calls**:
   - Use caching aggressively
   - Batch similar signals
   - Use fallback engine when possible

2. **Optimize Database**:
   - Use indexes
   - Batch writes
   - Archive old data

3. **Network Optimization**:
   - Use local IB Gateway
   - Minimize API calls
   - Cache responses

## Benchmarking

Run performance benchmarks:

```bash
# Test latency
python testing/benchmark.py

# Test throughput
python testing/throughput_test.py
```

## Scaling

### Horizontal Scaling

Not recommended - trading system should run on single instance.

### Vertical Scaling

1. Increase CPU for parallel processing
2. Increase RAM for caching
3. Use SSD for database

## Best Practices

1. Monitor performance continuously
2. Set up alerts for degradation
3. Regular performance reviews
4. Optimize based on metrics

