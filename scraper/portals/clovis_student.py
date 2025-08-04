# scraper/portals/clovis_student.py
# Updated to work with existing base.py structure

from scraper.portals.base import PortalEngine
from scraper.portals import register_portal  # Import from existing __init__.py
from playwright.async_api import Page
from bs4 import BeautifulSoup
from typing import Dict, Any, List
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type
from utils.ratelimiter import global_limiter
from utils.captcha_guard import ensure_not_captcha, CaptchaError


@register_portal("clovis_student")  # Use existing registration system
class ClovisStudentPortal(PortalEngine):
    """Clovis USD Student Portal scraper - works with existing base.py"""

    LOGIN = "https://qweb.clovisusd.k12.ca.us/StudentPortal"

    def __init__(self, page: Page, student_id: str, password: str):
        # Match existing base.py constructor signature
        super().__init__(page, student_id, password)

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=4, max=10),
        retry=retry_if_exception_type(Exception)
    )
    async def login(self) -> None:
        """Login to Clovis student portal"""
        # Start tracing like other portals
        await self.page.context.tracing.start(screenshots=True, snapshots=True)

        # Rate limiting using existing utils
        await global_limiter.acquire()

        await self.page.goto(self.LOGIN, wait_until="domcontentloaded")

        # Check for CAPTCHA using existing guard
        await ensure_not_captcha(self.page)

        # Fill credentials based on HTML inspection
        await self.page.fill("input#Pin", self.sid)  # id="Pin" name="Pin"
        await self.page.fill("input#Password", self.pw)  # id="Password" name="Password"

        # Tiny debounce to avoid timing issues
        await self.page.wait_for_timeout(200)

        # Submit form using the actual button
        await self.page.click("input#LoginButton")  # id="LoginButton" type="button"

        # Wait for redirect to confirm success - Clovis redirects to PortalMainPage
        await self.page.wait_for_url(lambda url: "PortalMainPage" in url, timeout=15_000)

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=4, max=10),
        retry=retry_if_exception_type(Exception)
    )
    async def fetch_grades(self) -> List[Dict[str, Any]]:
        """Extract grades - returns List[Dict] to match base.py signature"""
        # Rate limiting
        await global_limiter.acquire()

        # From the main page, click on "Marks" to navigate to grades
        await self.page.click("#Marks")  # Click the Marks menu item

        # Wait for the marks/grades page to load
        await self.page.wait_for_load_state("networkidle")

        # Check for CAPTCHA
        await ensure_not_captcha(self.page)

        # Get the content from the marks page
        html_dump = await self.page.content()

        parsed = self._parse_clovis_grades(html_dump)

        # Return List[Dict] format to match existing base.py signature
        return parsed

    def _parse_clovis_grades(self, html: str) -> List[Dict[str, Any]]:
        """Parse Clovis-specific grade format from SP1_Marks table"""
        soup = BeautifulSoup(html, "html.parser")
        courses = []

        # Look for the main grades table
        grades_table = soup.find("table", id="SP1_Marks")

        if grades_table:
            # Find the tbody section
            tbody = grades_table.find("tbody")
            if tbody:
                # Look for all grade rows (including altRow class)
                for row in tbody.find_all("tr"):
                    # Skip rows that don't have the right structure
                    if not row.get("class") or "altRow" not in row.get("class", []):
                        continue

                    cells = row.find_all("td")

                    if len(cells) >= 2:  # Need at least course name and grade
                        course_name = None
                        teacher_name = None
                        teacher_email = None
                        grade_text = None

                        # Look for course name and teacher in all cells
                        for cell in cells:
                            cell_text = cell.get_text(strip=True)

                            # Look for teacher
                            teacher_link = cell.find("a", href=lambda href: href and "mailto:" in href)
                            if teacher_link:
                                teacher_name = teacher_link.get_text(strip=True)

                            # Look for course name (meaningful text that's not a teacher name or grade)
                            elif (cell_text and
                                  cell_text not in ["&nbsp;", " ", ""] and
                                  not cell_text.isdigit() and
                                  len(cell_text) > 1 and
                                  course_name is None and
                                  "," not in cell_text and  # Teacher names have commas like "Green, K"
                                  cell_text not in ["A+", "A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D+", "D", "D-",
                                                    "F"]):
                                course_name = cell_text

                        # Look for grade in cells that might contain letter grades
                        for cell in cells:
                            cell_text = cell.get_text(strip=True)
                            # Look for letter grades (A, B, C, etc.)
                            if (cell_text and
                                    cell_text in ["A+", "A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D+", "D", "D-",
                                                  "F"]):
                                grade_text = cell_text
                                break

                        # Only add if we found both course name and grade
                        if course_name and grade_text and len(course_name) < 50:  # Sanity check on name length
                            course_data = {
                                "course_name": course_name,
                                "grade": grade_text,
                                "percentage": None  # Clovis might not show percentages
                            }

                            # Add teacher info if found
                            if teacher_name:
                                course_data["teacher"] = teacher_name

                            courses.append(course_data)

        return courses

    def _extract_letter_grade(self, grade_text: str) -> str:
        """Extract letter grade from grade text"""
        grade_text = grade_text.strip()

        # Handle "A (92%)" format
        if "(" in grade_text:
            return grade_text.split("(")[0].strip()

        # Handle pure letter grades
        if grade_text in ["A", "B", "C", "D", "F", "A+", "A-", "B+", "B-", "C+", "C-", "D+", "D-"]:
            return grade_text

        return grade_text

    def _extract_percentage(self, grade_text: str) -> float:
        """Extract percentage from grade text if available"""
        if "(" in grade_text and "%" in grade_text:
            try:
                percentage_part = grade_text.split("(")[1].replace(")", "").replace("%", "")
                return float(percentage_part)
            except (ValueError, IndexError):
                pass

        elif "%" in grade_text and "(" not in grade_text:
            try:
                return float(grade_text.replace("%", "").strip())
            except ValueError:
                pass

        return None