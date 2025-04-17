# begard-api

## Setup & Usage

1. **Install dependencies**

   ```bash
   pip install -r requirements.txt
   ```

2. **Run the API**

   ```bash
   uvicorn main:app --reload
   ```
   The API will be available at `http://127.0.0.1:8000` by default.

## Docker

You can also build and run the API using Docker:

1. **Build the Docker image**

   ```bash
   docker build -t begard-api .
   ```

2. **Run the Docker container**

   ```bash
   docker run -e DATABASE_URL="your_database_url_here" -p 8000:8000 begard-api
   ```
   Replace `your_database_url_here` with your actual database URL.

   The API will be available at `http://localhost:8000`.

3. **API Documentation**

   Visit `http://localhost:8000/docs` for interactive Swagger UI documentation.

3. **Endpoints**

   - **GET /health**
     - Returns: `{ "status": "ok" }`

   - **GET /products**
     - Returns dummy product data:
       ```json
       {
         "products": [
           {"id": 1, "name": "Product A", "price": 10.99},
           {"id": 2, "name": "Product B", "price": 15.49},
           {"id": 3, "name": "Product C", "price": 7.99}
         ]
       }
       ```

4. **Set the DATABASE_URL environment variable automatically**

   To ensure the `DATABASE_URL` environment variable is set every time you activate your Python virtual environment, add the following line to the end of your `venv/bin/activate` file:

   ```bash
   export DATABASE_URL="your_database_url_here"
   ```
   Replace `your_database_url_here` with your actual database URL.

   Now, whenever you run `source venv/bin/activate`, the `DATABASE_URL` variable will be set for your shell session.