"""Declarative conditions only; rules never execute code or perform network access."""
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from typing import Literal
from app.domain.classification import CATEGORIES


class Conditions(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    sender_equals: str | None=Field(default=None,max_length=320)
    sender_domain: str | None=Field(default=None,max_length=253)
    subject_contains: str | None=Field(default=None,max_length=200)
    body_contains: str | None=Field(default=None,max_length=200)
    category_is: str | None=Field(default=None,max_length=64)

    @field_validator('sender_equals','sender_domain','subject_contains','body_contains','category_is')
    @classmethod
    def nonempty(cls,value):
        if value is not None and not value: raise ValueError('empty condition')
        return value

    @model_validator(mode='after')
    def validate_conditions(self):
        if not any(v is not None for v in self.model_dump().values()): raise ValueError('condition required')
        if self.category_is is not None and self.category_is not in CATEGORIES: raise ValueError('invalid category')
        return self


class Action(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    category: str=Field(max_length=64)
    move_to_folder_id: str | None=Field(default=None,min_length=1,max_length=36)
    @field_validator('category')
    @classmethod
    def validate_category(cls,value):
        if value not in CATEGORIES: raise ValueError('invalid category')
        return value


class RuleDefinition(BaseModel):
    model_config=ConfigDict(extra='forbid')
    conditions: Conditions
    action: Action


def match_state(definition, message, text, category):
    c=definition.conditions;sender=(message.sender or '').strip().casefold();unknown=False
    if c.sender_equals:
        if not sender: unknown=True
        elif sender!=c.sender_equals.casefold():return False
    if c.sender_domain:
        if not sender or '@' not in sender: unknown=True
        elif sender.rsplit('@',1)[-1]!=c.sender_domain.casefold():return False
    if c.subject_contains:
        if message.subject is None: unknown=True
        elif c.subject_contains.casefold() not in message.subject.casefold():return False
    if c.body_contains:
        if not message.body or not text: unknown=True
        elif c.body_contains.casefold() not in text.casefold():return False
    if c.category_is:
        if category is None: unknown=True
        elif category!=c.category_is:return False
    return None if unknown else True


def matches(definition,message,text,category):
    return match_state(definition,message,text,category) is True


def select_rule(candidates):
    if not candidates:return None,False
    priority=min(r.priority for r,_ in candidates)
    top=[(r,d) for r,d in candidates if r.priority==priority]
    actions={d.action.model_dump_json() for _,d in top}
    if len(actions)>1:return None,True
    return min(top,key=lambda pair:pair[0].id),False
