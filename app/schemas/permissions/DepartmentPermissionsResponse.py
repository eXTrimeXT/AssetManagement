from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

class DepartmentPermissionsResponse(BaseModel):
    department: Optional[str] = Field(None, description="Название департамента (например, 'Активы RDC')")
    department_code: Optional[str] = Field(None, description="Код департамента (например, '10050099')")
    name_group: Optional[str] = Field(None, description="Группа/подразделение или short_name (например, 'RDC')")
    department_name: Optional[str] = Field(None, description="Группа/подразделение или short_name (например, 'RDC')")
    parent_department: Optional[str] = Field(None, description="Аббревиатура родительского департамента")

    model_config = ConfigDict(from_attributes=True)