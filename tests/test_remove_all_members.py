from unittest.mock import AsyncMock, call

import pytest
from telethon.errors import FloodWaitError, UserAdminInvalidError
from telethon.tl import types

from human_bot_operator import HumanBotOperator


@pytest.mark.asyncio
@pytest.mark.parametrize("owner_role", [
    types.ChatParticipantCreator(2),
    types.ChannelParticipantCreator(2, types.ChatAdminRights()),
])
async def test_lists_members_before_kicking_and_reports_each_result(owner_role, capsys, monkeypatch):
    members = [types.User(id=i, first_name=f"User {i}") for i in range(1, 6)]
    for member in members:
        member.participant = None
    members[1].participant = owner_role
    group = types.InputPeerChannel(123, 456)
    client = AsyncMock()
    client.get_input_entity.return_value = group
    client.get_participants.return_value = members
    client.get_me.return_value = members[0]
    sleep = AsyncMock()
    monkeypatch.setattr("human_bot_operator.asyncio.sleep", sleep)

    async def kick(entity, member):
        if client.kick_participant.await_count == 1:
            listing = capsys.readouterr().out
            for user in members:
                assert f"[成员] {user.id} {user.first_name}" in listing
            raise FloodWaitError(None, capture=7)
        if member.id == 4:
            raise UserAdminInvalidError(None)

    client.kick_participant.side_effect = kick
    await HumanBotOperator(client).remove_all_members(" -1000000000123 ")

    client.get_input_entity.assert_awaited_once_with(-1000000000123)
    client.get_participants.assert_awaited_once_with(group)
    assert client.kick_participant.await_args_list == [
        call(group, members[i]) for i in (2, 2, 3, 4)
    ]
    sleep.assert_awaited_once_with(7)
    assert "已移除 2 人，跳过 2 人，失败 1 人" in capsys.readouterr().out
