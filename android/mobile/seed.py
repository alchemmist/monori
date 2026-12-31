"""Synthetic loopback data for demo.sh only."""

import datetime
import json
from urllib.request import Request, urlopen


def call(path, data=None, method=None):
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    if isinstance(data, str):
        headers['Content-Type'] = 'application/x-www-form-urlencoded'
        data = data.encode()
    elif data:
        data = json.dumps(data).encode()
    request = Request('http://127.0.0.1:18419/api/' + path, data, headers, method=method)
    with urlopen(request, timeout=10) as response:
        return json.load(response)


token = None
call('auth/register', dict(email='demo@example.org', password='synthetic-test'))
token = call('auth/token', 'username=demo@example.org&password=synthetic-test')['access_token']
account = call('snapshot')['accounts'][0]['id']
call(f'accounts/{account}', dict(name='Everyday card'), 'PATCH')
call('accounts', dict(name='Travel fund', type='savings', currency='RUB', openingBalance=1500000))
for kind, name, categories in [
    ('expense', 'Essentials', [('Groceries', 'Green Market', -648090), ('Transport', 'Metro', -180000),
                               ('Coffee', 'Кофейня на Патриарших прудах', -36000)]),
    ('income', 'Earnings', [('Salary', 'Studio North', 9600000)]),
]:
    group = call('groups', dict(name=name, kind=kind))['id']
    for category, description, amount in categories:
        category_id = call('categories', dict(name=category, groupId=group))['id']
        for i in range(6):
            day = datetime.date.today() - datetime.timedelta(days=i * 31)
            call('transactions', dict(accountId=account, categoryId=category_id, amount=amount * (i + 1),
                                      description=description, date=str(day)))
