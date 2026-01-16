# Deployment Guide

## Pre-Deployment Checklist

Before deploying the trading system, ensure:

1. ✅ All dependencies installed (`pip install -r requirements.txt`)
2. ✅ Configuration file (`config.yaml`) is set up correctly
3. ✅ Database path is accessible
4. ✅ Log directory exists
5. ✅ Paper trading mode is enabled for initial testing

## Deployment Steps

### 1. Initial Setup

Run the deployment script:

```bash
python deployment/deploy.py
```

This will:
- Create necessary directories
- Check all dependencies
- Verify configuration
- Setup database
- Initialize RAG store
- Run safety checklist

### 2. Configuration

Edit `config.yaml`:

```yaml
mode: paper  # Start with paper trading

ib:
  host: 127.0.0.1
  port: 7497  # Paper trading port
  client_id: 1

risk:
  max_daily_loss_pct: 2.0
  max_position_size_pct: 10.0
  max_open_positions: 5
```

### 3. Start Paper Trading

```bash
python orchestrator/main.py
```

### 4. Monitor Dashboard

In another terminal:

```bash
python examples/run_dashboard.py
```

Access dashboard at: http://localhost:8501

### 5. Run Safety Checklist

Before live trading:

```bash
python testing/safety_checklist.py
```

## Paper Trading Phase

### Duration: Minimum 2 Weeks

During paper trading:

1. **Monitor Performance**:
   - Check dashboard daily
   - Review daily reports
   - Analyze agent decisions

2. **Track Metrics**:
   - Win rate
   - Average P&L
   - Agent approval rate
   - Risk limit usage

3. **Review Trades**:
   - Analyze winning trades
   - Review losing trades
   - Check agent reasoning

4. **Tune Parameters**:
   - Adjust risk limits if needed
   - Update agent prompts
   - Refine strategy parameters

## Live Trading Deployment

### Prerequisites

- ✅ Paper trading successful for 2+ weeks
- ✅ All safety checks passed
- ✅ Performance metrics acceptable
- ✅ Risk limits tested
- ✅ Emergency shutdown tested

### Steps

1. **Final Safety Check**:
   ```bash
   python testing/safety_checklist.py
   ```

2. **Update Configuration**:
   ```yaml
   mode: live  # Change to live
   ib:
     port: 7496  # Live trading port
   ```

3. **Start with Minimal Size**:
   - Use 1/10th of target position size
   - Monitor closely for first week

4. **Gradual Increase**:
   - Increase size by 10% per week if performance good
   - Never exceed risk limits

5. **Continuous Monitoring**:
   - Check dashboard multiple times daily
   - Review all trades
   - Monitor agent decisions

## Stress Testing

Before live deployment, run stress tests:

```bash
python testing/stress_test.py
```

This tests:
- Connection drop recovery
- LLM timeout handling
- Rapid market moves
- Database failures
- Rate limiting

## Backup and Recovery

### Database Backups

```bash
# Backup database
cp data/trading.db backups/trading_$(date +%Y%m%d).db
```

### Configuration Backups

```bash
# Backup config
cp config.yaml backups/config_$(date +%Y%m%d).yaml
```

### Recovery

1. Stop trading system
2. Restore database from backup
3. Verify configuration
4. Restart system

## Monitoring

### Daily Tasks

1. Check dashboard
2. Review daily report
3. Monitor risk limits
4. Check system health

### Weekly Tasks

1. Analyze performance metrics
2. Review agent decisions
3. Update playbooks if needed
4. Backup database

## Troubleshooting

### System Won't Start

1. Check database connection
2. Verify IB connection
3. Check logs for errors
4. Run safety checklist

### Poor Performance

1. Review agent decisions
2. Check strategy parameters
3. Analyze losing trades
4. Consider strategy adjustments

### Risk Limit Issues

1. Check risk configuration
2. Verify circuit breaker
3. Review recent trades
4. Adjust limits if needed

## Emergency Procedures

### Emergency Shutdown

1. Press Ctrl+C in trading loop
2. System will close all positions
3. Check logs for details

### Manual Override

1. Stop trading system
2. Manually close positions in TWS
3. Update circuit breaker state if needed
4. Restart system

## Support

For issues:
1. Check logs in `logs/` directory
2. Review error messages
3. Run safety checklist
4. Review documentation

