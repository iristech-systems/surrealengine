import asyncio
from typing import Dict, Any
from surrealengine import Document, StringField, IntField, DictField, ListField, DecimalField, SetField, OptionField, EmbeddedField
from surrealengine.schema import generate_schema_statements

class SubDoc(Document):
    name = StringField()

class TestModel(Document):
    # DictField should be object FLEXIBLE
    preferences = DictField()
    
    # Typed DictField
    metadata = DictField(field_type=StringField())
    
    # DecimalField should be decimal
    price = DecimalField()
    
    # SetField should be set<string>
    tags = SetField(StringField())
    
    # OptionField(DictField) should NOT have option<>
    optional_dict = OptionField(DictField())
    
    # OptionField(EmbeddedField) should NOT have option<>
    optional_doc = OptionField(EmbeddedField(SubDoc))
    
    # OptionField(StringField) SHOULD have option<>
    optional_str = OptionField(StringField())

    # Nested DictField
    nested_dict = DictField(schema={
        "key1": StringField(),
        "key2": IntField()
    })

    # ListField wrapping flexible DictField (v2.1.0 SCHEMAFULL fix)
    questions = ListField(field_type=DictField())

    # ListField wrapping EmbeddedField (v2.1.0 SCHEMAFULL fix)
    sub_items = ListField(field_type=EmbeddedField(SubDoc))

    class Meta:
        collection = "test_model"

def verify():
    statements = generate_schema_statements(TestModel)
    for stmt in statements:
        print(stmt)
        
    # Assertions
    statements_str = "\n".join(statements)
    
    assert "preferences ON test_model TYPE object FLEXIBLE" in statements_str
    assert "price ON test_model TYPE option<decimal>" in statements_str
    assert "tags ON test_model TYPE option<set<option<string>>>;" in statements_str # No VALUE clause
    assert "optional_dict ON test_model TYPE object FLEXIBLE" in statements_str
    assert "optional_doc ON test_model TYPE object" in statements_str
    assert "optional_str ON test_model TYPE option<string>" in statements_str
    
    # Recursive DictField checks
    assert "nested_dict ON test_model TYPE object FLEXIBLE" in statements_str
    assert "nested_dict.key1 ON test_model TYPE option<string>" in statements_str
    assert "nested_dict.key2 ON test_model TYPE option<int>" in statements_str

    # ListField(DictField()) and ListField(EmbeddedField()) checks
    assert "DEFINE FIELD questions ON test_model TYPE option<array<object>>;" in statements_str
    assert "DEFINE FIELD OVERWRITE questions.* ON test_model TYPE object FLEXIBLE;" in statements_str
    assert "DEFINE FIELD sub_items ON test_model TYPE option<array<object>>;" in statements_str
    assert "DEFINE FIELD OVERWRITE sub_items.* ON test_model TYPE object;" in statements_str
    assert "DEFINE FIELD sub_items.*.name ON test_model TYPE option<string>;" in statements_str
    
    print("\n✅ All schema assertions passed!")

if __name__ == "__main__":
    verify()
