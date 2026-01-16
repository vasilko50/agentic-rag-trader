# Security Guide

## API Key Management

### Environment Variables

Store sensitive keys in environment variables:

```bash
export OPENAI_API_KEY=your-key-here
export ANTHROPIC_API_KEY=your-key-here
```

### .env File

Create `.env` file (not committed to git):

```env
OPENAI_API_KEY=your-key-here
ANTHROPIC_API_KEY=your-key-here
IB_ACCOUNT=your-account
```

### Never Commit Keys

- ✅ Add `.env` to `.gitignore`
- ✅ Never hardcode keys in source
- ✅ Use environment variables
- ✅ Rotate keys regularly

## Database Security

### Encryption

Encrypt sensitive database fields:

```python
# Account numbers
# API keys
# Personal information
```

### Access Control

- Limit database access
- Use read-only mode for dashboard
- Separate credentials for live trading

### Backups

- Encrypt backups
- Store backups securely
- Test restore procedures

## Network Security

### IB Connection

- Use local IB Gateway (not TWS)
- Use VPN if remote
- Monitor connection logs
- Set up connection alerts

### API Security

- Use HTTPS for all API calls
- Validate SSL certificates
- Monitor API usage
- Set up rate limiting

## Access Control

### File Permissions

```bash
# Config files
chmod 600 config.yaml

# Database
chmod 600 data/trading.db

# Logs
chmod 644 logs/*.log
```

### User Permissions

- Run trading system as non-root user
- Limit file system access
- Use separate user for live trading

## Audit Trail

### Logging

All actions are logged:

- Trade executions
- Agent decisions
- Risk violations
- System errors

### Log Security

- Encrypt sensitive log entries
- Rotate logs regularly
- Archive old logs
- Monitor log access

## Configuration Security

### Config Validation

- Validate all configuration
- Check for sensitive data
- Verify risk limits
- Test configuration changes

### Version Control

- Don't commit sensitive config
- Use config templates
- Document all changes
- Review config changes

## Monitoring

### Security Alerts

Set up alerts for:

- Unauthorized access attempts
- Configuration changes
- Unusual trading activity
- System errors

### Regular Audits

- Review access logs weekly
- Check configuration monthly
- Audit API usage
- Review security settings

## Best Practices

1. **Principle of Least Privilege**:
   - Minimum required permissions
   - Separate accounts for different functions

2. **Defense in Depth**:
   - Multiple security layers
   - Fail-safe defaults

3. **Regular Updates**:
   - Update dependencies
   - Patch security vulnerabilities
   - Review security practices

4. **Incident Response**:
   - Document procedures
   - Test recovery
   - Have backup plans

## Compliance

### Data Protection

- Encrypt sensitive data
- Limit data retention
- Secure data deletion
- Comply with regulations

### Trading Regulations

- Follow broker requirements
- Comply with trading rules
- Document all trades
- Maintain audit trail

